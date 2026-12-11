"""The assistant side panel: three agent buttons, a chat transcript with action buttons, and an input line (3.3).
The panel only displays; answers come from services/assistant.py and actions are executed by MainWindow._assistant_do."""

from __future__ import annotations

import html

from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ...services.assistant import Action, Assistant, Reply
from .. import theme


class AssistantPanel(QFrame):
    WIDTH = 350

    def __init__(self, win) -> None:
        super().__init__()
        self.win = win
        self.setObjectName("assistant")
        self.setFixedWidth(self.WIDTH)
        self.bot = Assistant(win.session)
        self._log: list[tuple[str, str]] = []  # (who, text)
        self._started = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        head = QHBoxLayout()
        title = QLabel("Assistant")
        title.setObjectName("h2")
        self.btn_clear = QPushButton("Clear chat")
        self.btn_clear.setObjectName("icon")
        self.btn_clear.setToolTip("Erase the conversation below. Nothing in your roster changes")
        self.btn_close = QPushButton("Close")
        self.btn_close.setObjectName("icon")
        self.btn_close.setToolTip("Hide the assistant (Ctrl+J)")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.btn_clear)
        head.addWidget(self.btn_close)
        lay.addLayout(head)
        sub = QLabel("Works offline and is not an AI model: it reads your open roster and starts tasks.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        # the three task agents
        grid = QGridLayout()
        grid.setSpacing(6)
        self.btn_leave = QPushButton("Leave desk")
        self.btn_leave.setObjectName("warn")
        self.btn_leave.setToolTip("Paste leave requests in plain words; see the impact; apply as one undoable step")
        self.btn_check = QPushButton("Pre-flight check")
        self.btn_check.setObjectName("info")
        self.btn_check.setToolTip("Is this roster ready to send? A plain-words checklist with a fix button for each item")
        self.btn_auto = QPushButton("Month autopilot")
        self.btn_auto.setObjectName("secondary")
        self.btn_auto.setToolTip("Next month, generate, check, save and export in one go")
        grid.addWidget(self.btn_leave, 0, 0)
        grid.addWidget(self.btn_check, 0, 1)
        grid.addWidget(self.btn_auto, 1, 0, 1, 2)
        lay.addLayout(grid)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.setAccessibleName("Conversation")
        lay.addWidget(self.view, 1)
        self.chips_box = QWidget()
        self.chips = QGridLayout(self.chips_box)
        self.chips.setContentsMargins(0, 0, 0, 0)
        self.chips.setSpacing(6)
        lay.addWidget(self.chips_box)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask or type a task...")
        self.input.setAccessibleName("Message to the assistant")
        self.btn_send = QPushButton("Send")
        self.btn_send.setObjectName("primary")
        row.addWidget(self.input, 1)
        row.addWidget(self.btn_send)
        lay.addLayout(row)
        self.btn_send.clicked.connect(self.send)
        self.input.returnPressed.connect(self.send)
        self.btn_close.clicked.connect(win.toggle_assistant)
        self.btn_clear.clicked.connect(self.clear)
        self.btn_leave.clicked.connect(lambda: win.open_leave_desk())
        self.btn_check.clicked.connect(win.run_preflight)
        self.btn_auto.clicked.connect(win.run_autopilot)
        self.btn_clear.setEnabled(False)  # nothing to clear until the first message
        self.hide()

    # ------------------------------------------------------------ chat
    def start(self) -> None:
        if not self._started:
            self._started = True
            self.say_bot(self.bot.greeting())

    def refresh(self) -> None:
        """Follow the session: enable agents that apply now, refresh the suggested next steps."""
        s = self.win.session
        has = s.roster is not None
        busy = self.win.busy
        self.btn_leave.setEnabled(has and not busy)
        self.btn_check.setEnabled(has and not busy)
        self.btn_auto.setEnabled(has and not busy and not s.is_stale)
        if self.isVisible() and self._log and self._log[-1][0] == "bot":
            pass  # keep the last answer's buttons; they are rebuilt after the next message

    def clear(self) -> None:
        """Erase the transcript and the old action buttons; the suggestions for the current state stay available."""
        self._log.clear()
        self.input.clear()
        self._render()
        self._set_chips(self.bot.suggestions())

    def send(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        self.say_user(text)
        self.say_bot(self.bot.reply(text))

    def say_user(self, text: str) -> None:
        self._log.append(("user", text))
        self._render()

    def say_bot(self, reply: Reply | str) -> None:
        if isinstance(reply, str):
            reply = Reply(reply, self.bot.suggestions())
        self._log.append(("bot", reply.text))
        self._render()
        self._set_chips(reply.actions)

    def _set_chips(self, actions: list[Action]) -> None:
        while self.chips.count():
            w = self.chips.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for i, a in enumerate(actions[:6]):
            b = QPushButton(a.label)
            b.setObjectName("secondary")
            b.setToolTip(a.label)
            b.clicked.connect(lambda _=False, act=a: self.win._assistant_do(act))
            self.chips.addWidget(b, i // 2, i % 2)

    def _render(self) -> None:
        t = theme.tokens()
        rs = theme.roles()
        parts = []
        self.btn_clear.setEnabled(bool(self._log))
        if not self._log:
            parts.append(f"<p style='color:{t.muted};'>Chat cleared. Ask a question about your roster, or pick one of the "
                         "suggestions below.</p>")
        for who, text in self._log[-40:]:
            body = html.escape(text).replace("\n", "<br>")
            if who == "user":
                parts.append(f"<table width='100%'><tr><td width='18%'></td><td style='background:{rs['primary'].solid};"
                             f"color:{rs['primary'].on_solid}; padding:7px;'>{body}</td></tr></table><br>")
            else:
                parts.append(f"<table width='100%'><tr><td style='background:{t.surface2}; color:{t.text}; padding:7px; "
                             f"border:1px solid {t.border};'>{body}</td><td width='12%'></td></tr></table><br>")
        self.view.setHtml(f"<body style='color:{t.text}; font-size:13px;'>" + "".join(parts) + "</body>")
        self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum())
