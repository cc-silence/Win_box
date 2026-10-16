"""常驻交互终端服务：独占 PTY 通道，借用已认证 SSH，内容不进入日志。"""
from collections import deque
from threading import Event, Condition
import socket
import base64
from PySide6.QtCore import QObject, QThread, Signal, Slot


class TerminalWorker(QThread):
    output = Signal(str)
    status = Signal(str)
    def __init__(self,ssh,connection,parent=None,runner=None):
        super().__init__(parent)
        self.ssh,self.connection=ssh,connection
        self.runner=runner
        self.cancel=Event()
        self.condition=Condition()
        self.commands=deque()
        self.queued_bytes=0
        self.unacknowledged=0
        self.dimensions=(80,24)

    def enqueue(self,data):
        with self.condition:
            if self.queued_bytes+len(data)>65536:return False
            self.commands.append(data);self.queued_bytes+=len(data)
            self.condition.notify_all()
        return True

    def acknowledge(self,count):
        with self.condition:
            self.unacknowledged=max(0,self.unacknowledged-count)
            self.condition.notify_all()

    def stop(self):
        self.cancel.set()
        with self.condition:self.condition.notify_all()

    def resize(self,cols,rows):
        with self.condition:self.dimensions=(cols,rows)

    def run(self):
        channel=None
        history=None
        persistent=False
        try:
            if self.runner is not None:
                from .openwrt.command_runner import require_command_completion
                probe=self.runner.run('terminal_tmux',
                    'p=$(command -v tmux 2>/dev/null); test -n "$p" && test -x "$p" || exit 44; tmux -V',
                    timeout=10,cancel_event=self.cancel)
                require_command_completion(probe)
                if probe.exit_code==44:
                    self.status.emit('plain_missing')
                elif probe.exit_code!=0 or not (probe.stdout or '').strip().startswith('tmux '):
                    self.status.emit('plain_unavailable')
                else:
                    persistent=True
                    self.status.emit('persistent')
                if self.ssh._client is not self.connection or not self.ssh.connected:
                    raise ConnectionError()
                if persistent:
                    history=self.runner.run('terminal_history',
                        'tmux -L winbox capture-pane -p -S -2000 -E -1 -t winbox-terminal:0.0 2>/dev/null | tail -c 262144 | base64',
                        timeout=10,cancel_event=self.cancel)
                    require_command_completion(history)
                    if history.exit_code!=0:raise RuntimeError('Terminal history could not be read.')
                    channel=self.ssh.open_terminal(self.connection,self.cancel,
                        command='exec tmux -u -L winbox -f /dev/null new-session -A -s winbox-terminal')
                else:
                    channel=self.ssh.open_terminal(self.connection,self.cancel)
            else:
                self.status.emit('plain')
                channel=self.ssh.open_terminal(self.connection,self.cancel)
            channel.settimeout(0.2)
            self.status.emit("connected")
            if history is not None and history.stdout:
                data=base64.b64decode(''.join(history.stdout.split()),validate=True)[:262144]
                data=data.decode('utf-8',errors='ignore').encode('utf-8')
                for offset in range(0,len(data),32768):
                    chunk=data[offset:offset+32768]
                    self.unacknowledged+=len(chunk)
                    self.output.emit(base64.b64encode(chunk).decode('ascii'))
            previous=None
            while not self.cancel.is_set():
                if self.ssh._client is not self.connection or not self.ssh.connected:
                    raise ConnectionError()
                with self.condition:
                    dimensions=self.dimensions
                    pending=tuple(self.commands);self.commands.clear();self.queued_bytes=0
                if dimensions!=previous:
                    channel.resize_pty(width=dimensions[0],height=dimensions[1])
                    previous=dimensions
                for data in pending:
                    offset=0
                    while offset<len(data):
                        if self.cancel.is_set():return
                        sent=channel.send(data[offset:])
                        if sent<=0:raise ConnectionError()
                        offset+=sent
                with self.condition:
                    if self.unacknowledged>=262144:
                        self.condition.wait(0.2)
                        continue
                try:data=channel.recv(32768)
                except socket.timeout:continue
                if not data:break
                with self.condition:self.unacknowledged+=len(data)
                self.output.emit(base64.b64encode(data).decode("ascii"))
            if not self.cancel.is_set():self.status.emit("disconnected")
        except Exception:
            if not self.cancel.is_set():self.status.emit("failed")
        finally:
            if channel is not None:
                try:channel.close()
                except Exception:self.status.emit("close_failed")


class RouterTerminalService(QObject):
    """页签切换保留会话；换设备停旧通道，重连不自动重发命令。"""
    output=Signal(str)
    statusChanged=Signal(str)
    activityChanged=Signal()
    def __init__(self,owner):
        super().__init__(owner)
        self.owner=owner
        self.ssh=owner.openwrt_backend.ssh_client
        self.worker=None
        self.state="idle"
        self.session_mode="unknown"
        owner.openwrtSnapshotChanged.connect(self._connection_changed)

    @property
    def active(self):
        return self.worker is not None

    def start(self):
        if self.active or self.owner._shutting_down or not self.ssh.connected:return False
        worker=TerminalWorker(self.ssh,self.ssh._client,self,runner=getattr(self.owner.openwrt_backend,"command_runner",None))
        self.worker=worker
        self.session_mode="unknown"
        worker.output.connect(self.output)
        worker.status.connect(self._status)
        worker.finished.connect(self._finished)
        self._set_state("connecting")
        self.activityChanged.emit()
        worker.start()
        return True

    def _set_state(self,state):
        self.state=state
        self.statusChanged.emit(state)

    @Slot(str)
    def _status(self,state):
        if state in {"plain","plain_missing","plain_unavailable","persistent"}:
            self.session_mode=state
            return
        self._set_state(state)

    def send(self,text):
        if self.state!="connected" or self.worker is None:return False
        data=text.encode("utf-8")
        if not self.worker.enqueue(data):
            self._set_state("input_full")
            self._set_state("connected")
            return False
        return True

    def resize(self,cols,rows):
        if self.worker:self.worker.resize(max(2,min(cols,500)),max(2,min(rows,200)))

    def acknowledge(self,count):
        if self.worker:self.worker.acknowledge(max(0,min(count,32768)))

    def stop(self):
        if self.worker:
            self._set_state("stopping")
            self.worker.stop()

    @Slot()
    def _finished(self):
        worker=self.worker
        self.worker=None
        if self.state in {"connecting","connected","stopping"}:self._set_state("closed")
        else:self._set_state(self.state)
        if worker:worker.deleteLater()
        self.activityChanged.emit()

    @Slot(object)
    def _connection_changed(self,snapshot):
        if self.worker and (not self.ssh.connected or self.ssh._client is not self.worker.connection):
            self.stop()
