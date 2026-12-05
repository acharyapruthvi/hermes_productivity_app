import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from unittest.mock import patch
from PyQt6.QtWidgets import QMessageBox, QPushButton
from tests.test_projects import ProjectWorkflowTests
import main_window as mw

print("imports done", flush=True)
case = ProjectWorkflowTests("test_delete_project_keep_tasks_and_undo_restores_every_reference")
print("case constructed", flush=True)
case.setUp()
print("setup done", flush=True)
w = case.w
project = w.create_project("Disposable project")
print("project created", flush=True)
task = mw.new_task("Keep this task", 25)
task["project_id"] = project["id"]
w.data["tasks"].append(task)
w.select_project(project["id"])
w.projects_page.refresh()
delete = next(b for b in w.projects_page.findChildren(QPushButton) if b.text() == "Delete project")
print("before click", flush=True)
with patch.object(QMessageBox, "exec", return_value=0):
    delete.click()
print("after exec-only click", flush=True)
case.tearDown()
print("done", flush=True)
