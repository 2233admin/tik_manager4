# Tik Manager 4 · State Manager

在 Asset-Sequence 或 Asset-Sequence + USD 项目打开顶部 State Manager。选择序列并填写镜头号、帧段和帧率，新建镜头。已有镜头只需填写对应序列和镜头号，无需重复新建。面板上方指定入库位置，下方队列覆盖整个项目。

- 布局沿用 Sequences/{序列}/{镜头}/{工种}/{软件}/{工作名}/。共享资产延用 Assets。Inputs 存交接副本，Cache、Render、Review 分别存缓存、渲染和审片文件。
- 复制入库时只填工作名末尾，如 RainProxy。Tik 生成 SH046_Layout_RainProxy_v001.usdc，同一工作再次入库增加版本。入库只复制单文件，外部依赖和多层 USD 需单独检查。Cascadeur 文件由 standalone 保管。
- 加快照发布步骤时选已入库的工作版本。选择接收工种，再用同一工作版本添加接收步骤。发布锁定所选工作版本，接收取该工作最新的已发布快照。通过上移、下移决定顺序。移除步骤不删除文件。
- 执行会更新 Tik 原生发布记录及 live 版本。接收副本按版本写入 Inputs/{接收工种}，不会重写场景。目标同名但内容不同会报错。需要更新场景时，在宿主内重新指定引用。双击队列行打开所在文件夹。
- 队列存在 tikDatabase/shot_states.json。刷新可重读。请顺序操作，暂不支持多用户并发编辑。执行中途报错，之前成功的发布仍然有效。
- 测试在独立进程执行 python tests/state_manager_smoke.py，需要仓库根目录在 PYTHONPATH 并安装 PySide6。它用临时配置验证原生工作和发布版本、更新、旧版保留、重复执行、缺文件和窗口加载。
