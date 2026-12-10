# s14 调度器只负责看时间和排队。实际的 Agent 回合由 CLI 串行启动。
import json
import logging
import re
from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from .settings import SETTINGS
from .storage import atomic_write, file_lock


logger = logging.getLogger(__name__)
FIELD_LIMITS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
CRON_PART = re.compile(r"(?:\*(?:/[1-9][0-9]*)?|[0-9]+(?:-[0-9]+)?)")


def _parse_field(field: str, minimum: int, maximum: int) -> set[int]:
    values = set()
    for part in field.split(","):
        if not CRON_PART.fullmatch(part):
            raise ValueError(f"Invalid cron field: {field}")
        base, _, step = part.partition("/")
        if base == "*":
            start, end = minimum, maximum
        else:
            lower, _, upper = base.partition("-")
            start, end = int(lower), int(upper or lower)
        if not minimum <= start <= end <= maximum:
            raise ValueError(f"Cron field {field} must be within {minimum}-{maximum} in ascending order")
        values.update(range(start, end + 1, int(step) if step else 1))
    return values


@lru_cache(maxsize=256)
def _parse_cron(expression: str):
    fields = expression.split()
    if len(fields) != len(FIELD_LIMITS):
        raise ValueError("Cron needs five fields: minute hour day month weekday")
    values = tuple(_parse_field(field, *limits) for field, limits in zip(fields, FIELD_LIMITS))
    return fields, values


def validate_cron(expression: str) -> str | None:
    if not isinstance(expression, str):
        return "Cron expression must be a string"
    try:
        _parse_cron(expression)
    except ValueError as exc:
        return str(exc)
    return None


def cron_matches(expression: str, now: datetime) -> bool:
    if validate_cron(expression) is not None:
        return False
    fields, (minutes, hours, days, months, weekdays) = _parse_cron(expression)
    if now.minute not in minutes or now.hour not in hours or now.month not in months:
        return False
    # Python 的星期一是 0。cron 的星期天用 0，也接受 7。
    weekday = (now.weekday() + 1) % 7
    weekday_matches = weekday in weekdays or (weekday == 0 and 7 in weekdays)
    if fields[2] == "*":
        return weekday_matches
    if fields[4] == "*":
        return now.day in days
    # 同时指定每月几号和星期几时，其中一项满足就触发。
    return now.day in days or weekday_matches


@dataclass(frozen=True)
class CronJob:
    id: str
    cron: str
    prompt: str
    recurring: bool
    durable: bool


class CronScheduler:
    def __init__(self, path: Path):
        self.path = path.resolve() if not path.is_absolute() else path
        self._jobs: dict[str, CronJob] = {}
        self._last_fired: dict[str, str] = {}
        self._due: deque[CronJob] = deque()
        self._lock = Lock()
        self.durable_error = "Scheduler has not started"

    @contextmanager
    def running(self):
        with ExitStack() as stack:
            try:
                lock_path = self.path.with_suffix(".lock")
                if self.path.resolve() != self.path or lock_path.resolve() != lock_path:
                    raise ValueError("Unexpected scheduled task file path")
                # 同一项目只有一个 CLI 负责持久任务，避免两个终端同时触发或覆盖保存文件。
                self.path.parent.mkdir(parents=True, exist_ok=True)
                stack.enter_context(file_lock(lock_path, blocking=False))
                self._load_durable_jobs()
            except (OSError, ValueError, RuntimeError) as exc:
                self.durable_error = str(exc)
                logger.warning("[定时任务] 持久任务不可用 %s", exc)
            else:
                self.durable_error = ""

            stop = Event()
            watcher = Thread(target=self._watch, args=(stop,), name="cron-scheduler", daemon=True)
            watcher.start()
            try:
                yield
            finally:
                stop.set()
                watcher.join()
                self.durable_error = "Scheduler is stopped"

    def _load_durable_jobs(self) -> None:
        try:
            entries = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        if not isinstance(entries, list):
            raise ValueError("Scheduled task file must contain a JSON array")
        for entry in entries:
            try:
                job = CronJob(**{key: entry[key] for key in ("id", "cron", "prompt", "recurring", "durable")})
                if (
                    not isinstance(job.id, str) or not job.id or job.id in self._jobs
                    or not isinstance(job.prompt, str) or not job.prompt.strip()
                    or type(job.recurring) is not bool or job.durable is not True
                    or validate_cron(job.cron) is not None
                ):
                    raise ValueError("Invalid saved task")
            except (TypeError, KeyError, ValueError) as exc:
                # 损坏的单条记录可以跳过，其他持久任务仍会加载。
                logger.warning("[定时任务] 跳过无效记录 %s", exc)
                continue
            self._jobs[job.id] = job
            marker = entry.get("last_fired")
            if isinstance(marker, str):
                self._last_fired[job.id] = marker

    def _save(self, jobs: dict[str, CronJob], fired: dict[str, str]) -> None:
        entries = [{**asdict(job), "last_fired": fired.get(job.id)} for job in jobs.values() if job.durable]
        atomic_write(self.path, json.dumps(entries, ensure_ascii=False, indent=2) + "\n")

    def schedule_job(self, cron: str, prompt: str, recurring: bool = True, durable: bool = True) -> str:
        error = validate_cron(cron)
        if error:
            return f"Error: {error}"
        if not isinstance(prompt, str) or not prompt.strip():
            return "Error: prompt must be a non-empty string"
        if type(recurring) is not bool or type(durable) is not bool:
            return "Error: recurring and durable must be booleans"
        if durable and self.durable_error:
            return f"Error: Durable scheduling unavailable: {self.durable_error}"

        with self._lock:
            job = CronJob(f"cron_{uuid4().hex}", " ".join(cron.split()), prompt, recurring, durable)
            updated = {**self._jobs, job.id: job}
            try:
                if job.durable:
                    self._save(updated, self._last_fired)
            except (OSError, ValueError) as exc:
                return f"Error: Could not save scheduled task: {exc}"
            self._jobs = updated
        return json.dumps(asdict(job), ensure_ascii=False)

    def list_jobs(self) -> str:
        with self._lock:
            jobs = [asdict(job) for job in self._jobs.values()]
            pending = [asdict(job) for job in self._due]
        return json.dumps({"scheduled": jobs, "queued": pending}, ensure_ascii=False)

    def cancel_job(self, job_id: str) -> str:
        if not isinstance(job_id, str) or not job_id:
            return "Error: job_id must be a non-empty string"
        with self._lock:
            job = self._jobs.get(job_id)
            pending = deque(item for item in self._due if item.id != job_id)
            if job is None and len(pending) == len(self._due):
                return f"Error: Scheduled task not found: {job_id}"
            updated = self._jobs.copy()
            updated.pop(job_id, None)
            try:
                if job is not None and job.durable:
                    self._save(updated, self._last_fired)
            except (OSError, ValueError) as exc:
                return f"Error: Could not cancel scheduled task: {exc}"
            self._jobs = updated
            self._last_fired.pop(job_id, None)
            self._due = pending
        return f"Cancelled {job_id}"

    def _watch(self, stop: Event) -> None:
        # 等待下次检查，也允许 CLI 退出时立即唤醒。
        while not stop.wait(SETTINGS["scheduler"]["poll_seconds"]):
            self._enqueue_due(datetime.now())

    def _enqueue_due(self, now: datetime) -> None:
        minute = now.strftime("%Y-%m-%d %H:%M")
        with self._lock:
            for job in list(self._jobs.values()):
                try:
                    if self._last_fired.get(job.id) == minute or not cron_matches(job.cron, now):
                        continue
                    updated = self._jobs.copy()
                    fired = self._last_fired.copy()
                    if job.recurring:
                        fired[job.id] = minute
                    else:
                        del updated[job.id]
                    # 持久任务先落盘，再入队。写入失败就留到下次检查，避免状态只改了一半。
                    if job.durable:
                        self._save(updated, fired)
                    self._jobs, self._last_fired = updated, fired
                    self._due.append(job)
                except Exception:
                    logger.exception("[定时任务] %s 无法入队", job.id)

    def has_due_job(self) -> bool:
        with self._lock:
            return bool(self._due)

    def take_due_job(self) -> CronJob | None:
        with self._lock:
            return self._due.popleft() if self._due else None


CRON_TOOLS = [
    {
        "name": "schedule_cron",
        "description": "Schedule a prompt the user requested for a future turn. Use a five-field cron expression in local time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "cron": {"type": "string"},
                "prompt": {"type": "string", "minLength": 1},
                "recurring": {"type": "boolean", "description": "False runs once. Defaults to true."},
                "durable": {"type": "boolean", "description": "False keeps the job for this session only. Defaults to true."},
            },
            "required": ["cron", "prompt"],
        },
    },
    {
        "name": "list_crons",
        "description": "List scheduled prompts and triggered prompts waiting for an Agent turn.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "cancel_cron",
        "description": "Cancel a scheduled prompt and remove its queued occurrences by job ID.",
        "input_schema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
]
