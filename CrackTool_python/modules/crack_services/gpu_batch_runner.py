"""Multi-target adapter; process supervision and pause protocol stay shared."""

from threading import Event
from .hashcat_runner import HashcatRunner


class BatchHashcatRunner(HashcatRunner):
    def __init__(self, plan, progress_callback=None, message_callback=None, *, session, on_found,
                 queue_index=None, queue_total=None):
        ids = tuple(member["target_id"] for member in session.data["members"])
        def report(payload):
            if progress_callback is None:
                return
            payload = dict(payload, batch_ids=ids)
            if queue_index is not None:
                payload.update(job_index=queue_index, job_total=queue_total)
            if session.data.get("name_candidates"):
                for key in ("title", "job_text"):
                    if key in payload:
                        payload[key] = payload[key].replace("signal-names.txt", "信号名称（批量）")
            progress_callback(payload)
        super().__init__(plan, report, message_callback)
        self.session, self.on_found = session, on_found
        self.published = set()

    def _publish_found(self):
        for identity in self.session.results.keys() - self.published:
            self.on_found(identity)
            self.published.add(identity)

    def _output_arguments(self):
        return ["--outfile", str(self.session.folder / "results.txt"), "--outfile-format", "1,3",
                "--separator", "\t"]

    def _maybe_emit(self, title, force=False):
        super()._maybe_emit(title, force)
        self.session.collect_output()
        self._publish_found()

    def _query_show(self, mode_flag):
        self.session.query(self._stop_event)
        self._publish_found()
        return len(self.session.results) == len(self.session.data["members"]), ""

    def run(self):
        self.session.collect_output()
        self._publish_found()
        if len(self.session.results) == len(self.session.data["members"]):
            return {"cracked": True, "error": ""}
        self.session.queried = False
        result = super().run()
        try:
            # Cancellation must not discard passwords already confirmed by the engine.
            self.session.collect_output()
            if not self.session.queried and (self.session.folder / "hashcat.potfile").exists():
                self.session.query(Event())
            self._publish_found()
        except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
            result = dict(result, error=f"{result.get('error', '')}\nGPU 批量结果恢复失败：{exc}",
                          exhausted=False, retry_allowed=False)
        return result
