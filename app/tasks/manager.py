from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from app.settings import settings
from app.storage.db import DB


@dataclass
class TaskContext:
    task_id: str

    def emit(self, *, level: str, event_type: str, payload: dict[str, Any]) -> None:
        db = DB(settings.resolved_var_dir / "solo.db")
        db.append_task_event(
            task_id=self.task_id, level=level, event_type=event_type, payload=payload
        )
        db.close()

    def set_progress(self, current: int, total: int) -> None:
        db = DB(settings.resolved_var_dir / "solo.db")
        db.update_task_progress(task_id=self.task_id, current=current, total=total)
        db.close()
        # 进度事件由调用方按需 emit（可携带更多上下文，如当前公司/标题）


class TaskManager:
    """
    最小任务系统（进程内）：
    - 任务元数据与事件落 SQLite
    - 后台线程执行
    - 软取消：任务函数需主动查询 should_cancel()
    """

    def __init__(self, *, max_workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=max_workers)
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def create_task_id(self) -> str:
        return str(uuid.uuid4())

    def submit(
        self,
        *,
        type: str,
        params: dict[str, Any],
        fn: Callable[[TaskContext, Callable[[], bool]], Any],
    ) -> str:
        task_id = self.create_task_id()

        db = DB(settings.resolved_var_dir / "solo.db")
        db.create_task(task_id=task_id, type=type, params=params)
        db.append_task_event(
            task_id=task_id, level="info", event_type="log", payload={"msg": "任务已创建"}
        )
        db.close()

        cancel_event = threading.Event()
        with self._lock:
            self._cancel_flags[task_id] = cancel_event

        def should_cancel() -> bool:
            return cancel_event.is_set()

        def runner():
            db2 = DB(settings.resolved_var_dir / "solo.db")
            db2.update_task_status(task_id=task_id, status="running")
            db2.append_task_event(
                task_id=task_id, level="info", event_type="log", payload={"msg": "任务开始运行"}
            )
            db2.close()

            ctx = TaskContext(task_id=task_id)
            try:
                fn(ctx, should_cancel)
                if should_cancel():
                    db3 = DB(settings.resolved_var_dir / "solo.db")
                    db3.update_task_status(task_id=task_id, status="canceled")
                    db3.append_task_event(
                        task_id=task_id,
                        level="warn",
                        event_type="log",
                        payload={"msg": "任务已取消"},
                    )
                    db3.close()
                else:
                    db3 = DB(settings.resolved_var_dir / "solo.db")
                    db3.update_task_status(task_id=task_id, status="success")
                    db3.append_task_event(
                        task_id=task_id,
                        level="info",
                        event_type="log",
                        payload={"msg": "任务成功完成"},
                    )
                    db3.close()
            except Exception as e:  # noqa: BLE001
                db3 = DB(settings.resolved_var_dir / "solo.db")
                db3.update_task_status(task_id=task_id, status="failed", error_message=str(e))
                db3.append_task_event(
                    task_id=task_id,
                    level="error",
                    event_type="log",
                    payload={"msg": "任务失败", "error": str(e)},
                )
                db3.close()

        self._pool.submit(runner)
        return task_id

    def cancel(self, task_id: str) -> bool:
        with self._lock:
            ev = self._cancel_flags.get(task_id)
        if not ev:
            return False
        ev.set()
        return True
