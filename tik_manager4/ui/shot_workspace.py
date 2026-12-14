"""Native project/task trees shared by the work, publish, review and queue views."""

from tik_manager4.ui.Qt import QtCore, QtWidgets as W


class Workspace(W.QTabBar):
    BROWSER, WORK, PRODUCTS, ASSEMBLY, MEDIA, QUEUE, CREATE = range(7)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.panel = self.detail = None
        self._sizes = None
        self.setExpanding(False)
        self.setDrawBase(False)
        for text in ("项目浏览", "工作文件", "发布文件", "镜头组装", "媒体审片", "交接队列", "新建镜头"):
            self.addTab(text)
        self.currentChanged.connect(self.select_page)
        host.tasks_mcv.task_view.item_selected.connect(self.select_task)

    def browser_sizes(self):
        return self._sizes or self.host.splitter.sizes()

    def open_queue(self):
        if self.isEnabled():
            self.setCurrentIndex(self.QUEUE)

    def reset(self):
        if self.currentIndex():
            self.setCurrentIndex(self.BROWSER)

    def clear_detail(self):
        if self.detail is None:
            return
        if hasattr(self.detail, "shutdown"):
            self.detail.shutdown()
        self.panel.tabs.removeTab(self.panel.tabs.indexOf(self.detail))
        self.detail.hide()
        self.detail.deleteLater()
        self.detail = None

    def restore_browser(self):
        self.clear_detail()
        if self.panel:
            self.panel.hide()
            self.host.browser_layout.removeWidget(self.panel)
            self.panel.deleteLater()
            self.panel = None
        self.host.native_browser.show()
        self.host.splitter.widget(3).show()
        if self._sizes:
            self.host.splitter.setSizes(self._sizes)
            self._sizes = None
        self.host.work_buttons_frame.setVisible(self.host.buttons_visibility.isChecked())

    def select_page(self, index):
        if not index:
            self.restore_browser()
            return
        from tik_manager4.ui.dialog.shot_states import StateManager

        try:
            if self.panel is None:
                panel = StateManager(self.host.tik.project, self.host, workspace=self)
                self._sizes = self.host.splitter.sizes()
                self.host.native_browser.hide()
                self.host.splitter.widget(3).hide()
                self.host.work_buttons_frame.hide()
                # QDialog.hide() in Qt 6.8/6.9 leaves an implicit show queued when
                # embedded. A fast version jump would show the retired panel again.
                W.QWidget.setVisible(panel, False)
                self.host.browser_layout.addWidget(panel, 1)
                self.panel = panel
                width = sum(self._sizes)
                a = min(self._sizes[0], max(190, min(280, width // 6)))
                b = min(self._sizes[1], max(140, min(180, width // 9)))
                self.host.splitter.setSizes([a, b, width - a - b, 0])
                panel.show()
            self.show_page()
        except Exception as exc:
            self.reset()
            self.host.status_bar.showMessage(str(exc), 10000)

    def select_task(self, task):
        if self.panel is None:
            return
        self.panel.set_task(task)
        self.show_page()

    def show_page(self):
        from tik_manager4.ui.dialog.shot_states import Products, ShotMedia

        self.clear_detail()
        panel, page = self.panel, self.currentIndex()
        task = panel.shots.currentData()
        panel.file_bar.setVisible(page in (self.WORK, self.QUEUE))
        panel.task_bar.setVisible(page != self.CREATE)
        panel.message.clear()
        if page in (self.WORK, self.QUEUE, self.CREATE):
            panel.tabs.setCurrentIndex({self.WORK: 1, self.QUEUE: 0, self.CREATE: 2}[page])
            return
        if not task:
            self.detail = W.QLabel("在左侧选择任务")
            self.detail.setAlignment(QtCore.Qt.AlignCenter)
        elif page == self.PRODUCTS:
            self.detail = Products(task, panel)
        elif page == self.ASSEMBLY:
            from tik_manager4.ui.dialog.shot_assembly import AssemblyView

            self.detail = AssemblyView(panel.manager, task, panel)
        else:
            self.detail = ShotMedia(panel.manager, task, panel)
        self.detail.setWindowFlags(QtCore.Qt.Widget)
        panel.tabs.addTab(self.detail, self.tabText(page))
        panel.tabs.setCurrentWidget(self.detail)

    def review(self, task, path):
        active = self.panel.shots.currentData()
        if not active or active.id != task.id:
            if not self.host.jump_to_task(task.parent_sub.id, task.id):
                raise ValueError("无法在项目树中定位所选任务")
        self.setCurrentIndex(self.MEDIA)
        self.detail.select_output(path)

    def created(self, task):
        self.reset()
        self.host.refresh_project()
        self.host.jump_to_task(task.parent_sub.id, task.id)
        self.setCurrentIndex(self.WORK)

    def version_action(self, callback):
        if self.panel is not None:
            if self.currentIndex() == self.PRODUCTS and hasattr(self.detail, "locate"):
                source = self.detail
            elif self.currentIndex() in (self.QUEUE, self.WORK):
                source = self.panel
            else:
                source = None
            try:
                if not source or not source.locate():
                    self.host.status_bar.showMessage("请先选择工作版本或发布文件", 5000)
                    return
            except (ValueError, OSError) as exc:
                self.host.status_bar.showMessage(str(exc), 5000)
                return
        callback()

    def locate(self, work, version, element=None):
        """Select the real Tik work or publish in the original version browser."""
        self.reset()
        categories = self.host.categories_mcv
        task = work.parent_task
        if not self.host.jump_to_task(task.parent_sub.id, task.id, work.category):
            return False
        button = categories.publish_radio_button if element else categories.work_radio_button
        if not button.isChecked():
            button.click()
        categories.refresh()
        tree = categories.work_tree_view
        if not tree.select_by_id(work.id) or not tree.get_selected_item():
            return False
        versions = self.host.versions_mcv
        versions.set_version(version)
        if element:
            for label, key in versions.element_mapping.items():
                if key == element:
                    versions.element.element_combo.setCurrentText(label)
                    break
            if versions.get_selected_element_type() != element:
                return False
        return versions.get_selected_version_number() == version
