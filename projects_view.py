"""Research-project and task-detail widgets for the desktop app."""
from datetime import datetime
import uuid

from PyQt6.QtCore import QDate, QDateTime, Qt
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

import research as rs
from research_view import DeadlineDialog, ReadingPanel, RunLogPanel, deadline_html


class ProjectDialog(QDialog):
    def __init__(self, parent=None, project=None):
        super().__init__(parent)
        self.setWindowTitle("Edit project" if project else "New research project")
        self.title = QLineEdit(project.get("title", "") if project else "")
        self.title.setPlaceholderText("For example: Mars spectroscopy")
        self.description = QPlainTextEdit(project.get("description", "") if project else "")
        self.description.setPlaceholderText("What is the goal, and what does done look like?")
        self.description.setMaximumHeight(130)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Project", self.title)
        form.addRow("Description", self.description)
        form.addRow(buttons)

    def accept(self):
        if self.title.text().strip():
            super().accept()

    def values(self):
        return self.title.text().strip(), self.description.toPlainText().strip()


class TaskDetailsDialog(QDialog):
    def __init__(self, parent, task, projects):
        super().__init__(parent)
        self.setWindowTitle("Task details")
        self.setMinimumWidth(430)
        self.title = QLineEdit(task["title"])
        self.project = QComboBox()
        self.project.addItem("Inbox / no project", "")
        for p in projects:
            self.project.addItem(p["title"], p["id"])
        idx = self.project.findData(task.get("project_id", ""))
        self.project.setCurrentIndex(max(0, idx))
        self._projects = projects
        self.group = QComboBox()
        self._refresh_groups(task.get("group_id", ""))
        self.project.currentIndexChanged.connect(lambda _index: self._refresh_groups())
        self.estimate = QSpinBox()
        self.estimate.setRange(5, 480)
        self.estimate.setSingleStep(5)
        self.estimate.setSuffix(" min")
        self.estimate.setValue(task.get("minutes") or 25)
        self.actual = QSpinBox()
        self.actual.setRange(0, 10000)
        self.actual.setSuffix(" min")
        self.actual.setValue(int(task.get("actual_minutes", 0)))
        self.due_enabled = QCheckBox("Due date and time")
        self.due = QDateTimeEdit(QDateTime.currentDateTime())
        self.due.setCalendarPopup(True)
        self.due.setDisplayFormat("ddd MMM d, h:mm AP")
        if task.get("due"):
            self.due.setDateTime(QDateTime(datetime.fromisoformat(task["due"])))
            self.due_enabled.setChecked(True)
        self.due.setEnabled(self.due_enabled.isChecked())
        self.due_enabled.toggled.connect(self.due.setEnabled)
        self.schedule_enabled = QCheckBox("Work on it at")
        self.schedule = QDateTimeEdit(QDateTime.currentDateTime())
        self.schedule.setCalendarPopup(True)
        self.schedule.setDisplayFormat("ddd MMM d, h:mm AP")
        if task.get("scheduled_start"):
            dt = datetime.fromisoformat(task["scheduled_start"])
            self.schedule.setDateTime(QDateTime(dt))
            self.schedule_enabled.setChecked(True)
        self.schedule.setEnabled(self.schedule_enabled.isChecked())
        self.schedule_enabled.toggled.connect(self.schedule.setEnabled)
        self.recurrence = QComboBox()
        for label, value in (("Does not repeat", ""), ("Daily", "daily"), ("Weekdays", "weekdays"),
                             ("Weekly", "weekly"), ("Monthly", "monthly")):
            self.recurrence.addItem(label, value)
        self.recurrence.setCurrentIndex(max(0, self.recurrence.findData(task.get("repeat", ""))))
        self.reminder = QSpinBox()
        self.reminder.setRange(0, 1440)
        self.reminder.setSingleStep(5)
        self.reminder.setSpecialValueText("No reminder")
        self.reminder.setSuffix(" min before")
        self.reminder.setValue(int(task.get("reminder_minutes", 0) or 0))
        self.on_today = QCheckBox("Show on Today")
        self.on_today.setChecked(not task.get("off_today"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form = QFormLayout(self)
        form.addRow("Task", self.title)
        form.addRow("Project", self.project)
        form.addRow("Group", self.group)
        form.addRow("Estimate", self.estimate)
        form.addRow("Actual so far", self.actual)
        form.addRow(self.due_enabled, self.due)
        form.addRow(self.schedule_enabled, self.schedule)
        form.addRow("Repeat", self.recurrence)
        form.addRow("Reminder", self.reminder)
        form.addRow("", self.on_today)
        form.addRow(buttons)

    def _refresh_groups(self, selected_group=""):
        project_id = self.project.currentData()
        project = next((p for p in self._projects if p.get("id") == project_id), None)
        self.group.clear()
        self.group.addItem("Ungrouped", "")
        for group in sorted((project or {}).get("groups", []), key=lambda g: g.get("order", 0)):
            self.group.addItem(group["title"], group["id"])
        index = self.group.findData(selected_group)
        self.group.setCurrentIndex(max(0, index))

    def accept(self):
        if self.title.text().strip():
            super().accept()

    def apply(self, task):
        task.update({
            "title": self.title.text().strip()[:120],
            "project_id": self.project.currentData(),
            "group_id": self.group.currentData() or "",
            "minutes": self.estimate.value(),
            "actual_minutes": self.actual.value(),
            "due": self.due.dateTime().toPyDateTime().replace(microsecond=0).isoformat(timespec="minutes")
                if self.due_enabled.isChecked() else "",
            "scheduled_start": self.schedule.dateTime().toPyDateTime().replace(microsecond=0).isoformat(timespec="minutes")
                if self.schedule_enabled.isChecked() else "",
            "repeat": self.recurrence.currentData(),
            "reminder_minutes": self.reminder.value(),
        })
        if self.on_today.isChecked():
            task.pop("off_today", None)
        else:
            task["off_today"] = True
        return task


class ProjectsPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        header = QHBoxLayout()
        title = QLabel("Research projects")
        title.setObjectName("title")
        add = QPushButton("New project")
        add.setObjectName("primary")
        add.clicked.connect(window.add_project_dialog)
        # Ramble sits in the header, as on the web page: always visible, project selected or not
        self.ramble_button = QPushButton("Ramble…")
        self.ramble_button.setToolTip("Talk or type about a project; Hermes turns it into groups and tasks (Ctrl+R)")
        self.ramble_button.clicked.connect(window.open_ramble)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.ramble_button)
        header.addWidget(add)
        outer.addLayout(header)

        body = QHBoxLayout()
        self.project_list = QListWidget()
        self.project_list.setMaximumWidth(260)
        self.project_list.setMinimumWidth(180)  # the action buttons used to squeeze it to nothing
        self.project_list.currentItemChanged.connect(self._selected)
        body.addWidget(self.project_list)
        right = QFrame()
        right.setObjectName("card")
        lay = QVBoxLayout(right)
        self.project_title = QLabel("Choose a project")
        self.project_title.setObjectName("title2")
        self.description = QLabel("Keep related research tasks together, then work from one focused list.")
        self.description.setWordWrap(True)
        self.description.setObjectName("secondary")
        self.stats = QLabel("")
        self.stats.setObjectName("caption")
        self.deadline_lbl = QLabel("")
        self.deadline_lbl.setWordWrap(True)
        self.deadline_lbl.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.project_title)
        lay.addWidget(self.description)
        lay.addWidget(self.stats)
        lay.addWidget(self.deadline_lbl)
        actions = QHBoxLayout()
        more = QHBoxLayout()  # a second row, so the buttons fit a normal window width
        edit = QPushButton("Edit project")
        edit.clicked.connect(window.edit_project_dialog)
        delete = QPushButton("Delete project…")
        delete.setObjectName("danger")
        delete.clicked.connect(self.delete_project_dialog)
        new_task = QPushButton("Add task")
        new_task.clicked.connect(window.add_project_task)
        gen_tasks = QPushButton("AI suggest")
        gen_tasks.setObjectName("secondary")
        gen_tasks.clicked.connect(lambda: window.generate_project_tasks(self.selected_project_id()))
        template = QPushButton("Use a template")
        template.clicked.connect(window.use_template_dialog)
        schedule = QPushButton("Schedule today")
        schedule.clicked.connect(lambda: window.schedule_project_tasks(self.selected_project_id()))
        new_group = QPushButton("New group")
        new_group.clicked.connect(self._new_group_dialog)
        self.work_on_group_button = QPushButton("Work on group")
        self.work_on_group_menu = QMenu(self.work_on_group_button)
        self.work_on_group_button.setMenu(self.work_on_group_menu)
        actions.addWidget(new_task)
        actions.addWidget(new_group)
        actions.addWidget(self.work_on_group_button)
        actions.addWidget(schedule)
        actions.addStretch()
        # one menu button keeps the rows short enough for the smallest window
        self.deadline_button = QPushButton("Deadline")
        self.deadline_button.setToolTip("Give the project a hard date; Hermes plans backward from it")
        deadline_menu = QMenu(self.deadline_button)
        deadline_menu.addAction("Set deadline…", self.deadline_dialog)
        self.plan_back_action = deadline_menu.addAction("Plan backward…", self.plan_backward_dialog)
        self.plan_back_action.setToolTip("Give each open task a target date between now and the deadline")
        self.remove_deadline_action = deadline_menu.addAction("Remove deadline", self.remove_deadline)
        self.deadline_button.setMenu(deadline_menu)
        actions.insertWidget(actions.count() - 1, self.deadline_button)  # before the stretch
        more.addWidget(gen_tasks)
        more.addWidget(template)
        more.addWidget(edit)
        more.addWidget(delete)
        more.addStretch()
        lay.addLayout(actions)
        lay.addLayout(more)
        self.task_list = QTreeWidget()
        self.task_list.setHeaderHidden(True)
        self.task_list.setRootIsDecorated(True)
        self.task_list.itemDoubleClicked.connect(self._edit_task_item)
        self.task_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.task_list.customContextMenuRequested.connect(self._group_menu)
        tasks_tab = QWidget()
        tl = QVBoxLayout(tasks_tab)
        tl.setContentsMargins(0, 8, 0, 0)
        hint = QLabel("Double-click a task for details · right-click a group to rename, move or delete it")
        hint.setObjectName("caption")
        tl.addWidget(hint)
        tl.addWidget(self.task_list, 1)
        self.reading = ReadingPanel(window)
        self.runs = RunLogPanel(window)
        self.tabs = QTabWidget()
        self.tabs.addTab(tasks_tab, "Tasks")
        self.tabs.addTab(self.reading, "Reading list")
        self.tabs.addTab(self.runs, "Run log")
        lay.addWidget(self.tabs, 1)
        body.addWidget(right, 1)
        outer.addLayout(body, 1)

    def refresh(self):
        selected = self.window.data.get("selected_project_id", "")
        self.project_list.blockSignals(True)
        self.project_list.clear()
        for project in self.window.data.get("projects", []):
            st = rs.deadline_status(self.window.data, project)
            label = project["title"]
            if st and st["status"] not in ("done",):
                flag = "⚠ " if st["status"] in ("behind", "past") else ""
                label += f"   {flag}{st['days_left']}d" if st["days_left"] >= 0 else f"   ⚠ {st['when']}"
            item = QListWidgetItem(label)
            item.setToolTip(st["headline"] if st else project["title"])
            item.setData(Qt.ItemDataRole.UserRole, project["id"])
            self.project_list.addItem(item)
            if project["id"] == selected:
                self.project_list.setCurrentItem(item)
        self.project_list.blockSignals(False)
        if not self.window.data.get("projects"):
            self.project_title.setText("No projects yet")
            self.description.setText("Create a project for a paper, analysis, proposal or other research goal.")
            self.stats.clear()
        self.refresh_tasks()

    def selected_project_id(self):
        project = self.window.current_project()
        return project["id"] if project else ""

    def _selected(self, item, _previous=None):
        if item:
            self.window.select_project(item.data(Qt.ItemDataRole.UserRole))

    def _edit_task_item(self, item, _column=0):
        if item.parent():
            self.window.edit_task(item.data(0, Qt.ItemDataRole.UserRole))

    def delete_project_dialog(self):
        project = self.window.current_project()
        if not project:
            return
        box = self.build_delete_box(project)
        box.exec()
        choice = box.clickedButton()
        if choice is box.keep_button:
            self.window.delete_project(project["id"], keep_tasks=True)
        elif choice is box.delete_button:
            self.window.delete_project(project["id"], keep_tasks=False)

    def build_delete_box(self, project):
        """Confirmation with the task counts; 'keep tasks' is the default, deleting them is destructive."""
        tasks = [t for t in self.window.data.get("tasks", []) if t.get("project_id") == project["id"]]
        done = sum(1 for t in tasks if t.get("done"))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete project")
        box.setText(f"Delete {project['title']}? It has {len(tasks) - done} open and {done} done "
                    f"task{'s' if len(tasks) != 1 else ''}.")
        box.setInformativeText("Keeping the tasks moves them out of the project. A backup is made first, "
                               "and you can Undo from the status bar for a few seconds.")
        box.keep_button = box.addButton("Delete project, keep tasks", QMessageBox.ButtonRole.AcceptRole)
        box.delete_button = box.addButton("Delete project and its tasks", QMessageBox.ButtonRole.DestructiveRole)
        box.delete_button.setObjectName("danger")
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(box.keep_button)
        box.setEscapeButton(QMessageBox.StandardButton.Cancel)
        return box

    def deadline_dialog(self):
        project = self.window.current_project()
        if not project:
            return
        dlg = DeadlineDialog(self, project)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            when, label = dlg.values()
            self.window.set_project_deadline(project["id"], when, label)
            st = rs.deadline_status(self.window.data, project)
            if st and st["open"] and st["days_left"] > 0 and QMessageBox.question(
                    self, "Plan backward", f"{st['headline']}.\n\nGive the open tasks target dates now?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes:
                self.plan_backward_dialog()

    def remove_deadline(self):
        project = self.window.current_project()
        if project and project.get("deadline"):
            self.window.set_project_deadline(project["id"], "")

    def plan_backward_dialog(self):
        project = self.window.current_project()
        if not project:
            return
        try:
            plan = self.window.deadline_plan(project["id"])
        except ValueError as e:
            QMessageBox.information(self, "Plan backward", str(e))
            return
        if not plan["changes"]:
            QMessageBox.information(self, "Plan backward", plan["summary"] + "\n\nEvery open task already has a date.")
            return
        listing = "\n".join(f"• {c['due'][:10]}  {c['title']}" for c in plan["changes"][:14])
        more = len(plan["changes"]) - 14
        kept = sum(1 for t in self.visible_tasks() if not t.get("done") and t.get("due"))
        box = QMessageBox(self)
        box.setWindowTitle("Plan backward")
        box.setText(plan["summary"])
        box.setInformativeText(listing + (f"\n…and {more} more" if more > 0 else "")
                               + (f"\n\n{kept} task(s) that already have a date keep it." if kept else ""))
        go = box.addButton(f"Set {len(plan['changes'])} target dates", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(go)
        box.exec()
        if box.clickedButton() is go:
            self.window.apply_deadline_plan(project["id"])

    def _new_group_dialog(self):
        if not self.window.current_project():
            return
        title, ok = QInputDialog.getText(self, "New group", "Group name (for example Figures):")
        if ok and title.strip():
            self.create_group(title)

    def _group_menu(self, pos):
        item = self.task_list.itemAt(pos)
        if not item or item.data(0, Qt.ItemDataRole.UserRole + 1) != "group":
            return
        group_id = item.data(0, Qt.ItemDataRole.UserRole)
        project = self.window.current_project()
        menu = QMenu(self)
        if group_id:
            menu.addAction("Work on this group", lambda: self.window.start_group(project["id"], group_id))
            menu.addSeparator()
            menu.addAction("Rename…", lambda: self._rename_dialog(group_id))
            menu.addAction("Move up", lambda: self.move_group(group_id, -1))
            menu.addAction("Move down", lambda: self.move_group(group_id, 1))
            menu.addSeparator()
            menu.addAction("Delete group (keeps its tasks)", lambda: self.delete_group(group_id))
        else:
            menu.addAction("New group…", self._new_group_dialog)
        menu.exec(self.task_list.viewport().mapToGlobal(pos))

    def _rename_dialog(self, group_id):
        group = next((g for g in (self.window.current_project() or {}).get("groups", [])
                      if g.get("id") == group_id), None)
        if not group:
            return
        title, ok = QInputDialog.getText(self, "Rename group", "Group name:", text=group["title"])
        if ok:
            self.rename_group(group_id, title)

    def _fill_work_menu(self, project, groups):
        self.work_on_group_menu.clear()
        for group in groups:  # start_group explains it if the group has nothing open
            action = self.work_on_group_menu.addAction(group["title"])
            action.triggered.connect(lambda _c=False, g=group["id"]: self.window.start_group(project["id"], g))
        self.work_on_group_button.setEnabled(bool(groups))

    def visible_tasks(self):
        pid = self.window.data.get("selected_project_id", "")
        return [t for t in self.window.data["tasks"] if t.get("project_id") == pid]

    def create_group(self, title):
        project = self.window.current_project()
        title = title.strip()
        if not project or not title:
            return None
        groups = project.setdefault("groups", [])
        group = {
            "id": uuid.uuid4().hex[:8],
            "title": title[:120],
            "order": max((g.get("order", 0) for g in groups), default=-1) + 1,
        }
        groups.append(group)
        self.window.save_data()
        self.refresh_tasks()
        return group

    def rename_group(self, group_id, title):
        project = self.window.current_project()
        title = title.strip()
        group = next((g for g in (project or {}).get("groups", []) if g.get("id") == group_id), None)
        if not group or not title:
            return False
        group["title"] = title[:120]
        self.window.save_data()
        self.refresh_tasks()
        return True

    def move_group(self, group_id, direction):
        project = self.window.current_project()
        groups = sorted((project or {}).get("groups", []), key=lambda g: g.get("order", 0))
        index = next((i for i, g in enumerate(groups) if g.get("id") == group_id), -1)
        target = index + (-1 if direction < 0 else 1) if direction else index
        if index < 0 or not 0 <= target < len(groups):
            return False
        groups[index], groups[target] = groups[target], groups[index]
        for order, group in enumerate(groups):
            group["order"] = order
        project["groups"][:] = groups
        self.window.save_data()
        self.refresh_tasks()
        return True

    def delete_group(self, group_id):
        project = self.window.current_project()
        groups = (project or {}).get("groups", [])
        if not any(g.get("id") == group_id for g in groups):
            return False
        project["groups"] = [g for g in groups if g.get("id") != group_id]
        for order, group in enumerate(project["groups"]):
            group["order"] = order
        for task in self.window.data.get("tasks", []):
            if task.get("project_id") == project["id"] and task.get("group_id") == group_id:
                task["group_id"] = ""
        self.window.save_data()
        self.refresh_tasks()
        return True

    def refresh_tasks(self):
        project = self.window.current_project()
        self.project_title.setText(project["title"] if project else "Choose a project")
        self.description.setText(project.get("description", "") if project else
                                 "Keep related research tasks together, then work from one focused list.")
        tasks = self.visible_tasks() if project else []
        done = sum(bool(t.get("done")) for t in tasks)
        estimate = sum(t.get("minutes") or 0 for t in tasks if not t.get("done"))
        actual = sum(t.get("actual_minutes") or 0 for t in tasks)
        self.stats.setText(f"{done}/{len(tasks)} done  ·  {estimate} min estimated remaining  ·  {actual} min actual")
        st = rs.deadline_status(self.window.data, project) if project else None
        self.deadline_lbl.setText(deadline_html(st))
        self.deadline_lbl.setVisible(bool(st))
        self.plan_back_action.setEnabled(bool(st and st["days_left"] > 0 and st["open"]))
        self.remove_deadline_action.setEnabled(bool(st))
        self.deadline_button.setEnabled(project is not None)
        if project:
            papers = project.get("papers", [])
            unread = sum(1 for p in papers if p.get("status") != "read")
            self.tabs.setTabText(1, f"Reading list ({unread})" if unread else "Reading list")
            self.tabs.setTabText(2, f"Run log ({len(project.get('runs', []))})" if project.get("runs") else "Run log")
        self.reading.refresh()
        self.runs.refresh()
        expanded = {
            self.task_list.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole):
                self.task_list.topLevelItem(i).isExpanded()
            for i in range(self.task_list.topLevelItemCount())
        }
        self.task_list.clear()
        groups = sorted(project.get("groups", []) if project else [], key=lambda g: g.get("order", 0))
        self._fill_work_menu(project, groups)
        for group in groups + [{"id": "", "title": "Ungrouped"}]:
            group_id = group["id"]
            group_tasks = [t for t in tasks if t.get("group_id", "") == group_id] if group_id else [
                t for t in tasks if t.get("group_id", "") not in {g["id"] for g in groups}
            ]
            done_count = sum(bool(t.get("done")) for t in group_tasks)
            remaining = sum(t.get("minutes") or 25 for t in group_tasks if not t.get("done"))
            hint = " · Large group — split it?" if sum(not t.get("done") for t in group_tasks) > 8 else ""
            header = QTreeWidgetItem([
                f"{group['title']} — {done_count}/{len(group_tasks)} done · {remaining} min left{hint}"
            ])
            header.setData(0, Qt.ItemDataRole.UserRole, group_id)
            header.setData(0, Qt.ItemDataRole.UserRole + 1, "group")
            self.task_list.addTopLevelItem(header)
            for task in group_tasks:
                mark = "✓" if task.get("done") else "○"
                timing = f"{task.get('actual_minutes', 0)}/{task.get('minutes') or 25} min"
                child = QTreeWidgetItem([f"{mark}  {task['title']}    —    {timing}"])
                child.setData(0, Qt.ItemDataRole.UserRole, task["id"])
                header.addChild(child)
            header.setExpanded(expanded.get(group_id, True))
