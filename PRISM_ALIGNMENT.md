# 镜头工作流覆盖范围 · Tik Manager 4

**镜头建档、按参数建场景、选版交接、本机出图和同帧审片已能连起来用。** 当前版本保留 Tik 原生项目树、工种、版本号、发布记录和界面主题。对照范围为独立版及 Blender、Houdini 的镜头工作流。下表的「可用」只指该行列出的操作。

## 按日常操作核对

| Prism 官方参考 | 当前覆盖 | 在本版怎么做 | 边界 |
| --- | --- | --- | --- |
| [Project Browser · Scenefiles](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 可用 | Ctrl+Shift+J 定位任务。用工作文件表搜索、筛选最新版、拖入文件、预览名称、登记版本与说明，双击调用系统关联程序。 | 一次入库一个文件，资产树由 Tik 管理。 |
| [项目设置与工种](https://prism-pipeline.com/docs/latest/general/settings/project/) | 部分 | 新建镜头时选择项目中启用的镜头工种。可设帧率、分辨率、帧段与预留帧，并检查已保存场景。 | 工种定义沿用 Tik。当前需要手动点检查。 |
| [目录与命名](https://prism-pipeline.com/docs/latest/general/folderStructure/) | 部分 | 管理员可改工作名后缀、接收文件名及路径、缓存、渲染、审片目录，保存前预览并检查冲突。 | 工作主路径和发布编号由 Tik 管理。模板只支持列明的变量，已有目录不迁移。 |
| [Products](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 可用 | 「发布文件」按工作、类型、版本、作者、备注搜索。单文件可指定发布版接收，含快照和 USD。 | 文件包使用 Tik 原生导入器。 |
| [Master 版本](https://prism-pipeline.com/docs/latest/general/settings/project/) | 部分 | 可锁定某版、跟随最新同类型或 Tik Promote。USD 的 LIVE 和 PROMOTED 指向编号产物。 | Tik 别名与 Prism Master 语义不同。接收副本需重新执行接收和场景更新。没有媒体 Master。 |
| [State Manager](https://prism-pipeline.com/docs/latest/general/State%20Manager/) | 部分 | 一条有序队列，按镜头或接收、发布、渲染、拍屏过滤。支持启停、排序、预检、执行可见项或选中项，重复执行复用未变的文件。 | 队列在项目数据库中，未嵌入 DCC 场景。接收文件和写入场景分两步。 |
| [逐步发布说明](https://prism-pipeline.com/docs/latest/general/miscellaneous/statecomments/) | 可用 | 单步说明优先，留空使用批次说明。发布说明写到 Tik 编号发布记录。 | 修改说明不回写已发布的历史记录。 |
| [Scene Building](https://prism-pipeline.com/docs/latest/general/scene-building/) | 部分 | 「按镜头新建场景」可为空场景，也可带入同一工种已接收的输入。新场景包含预留帧、FPS、尺寸，独立进程重开校验后登记 v001。 | 当前由用户勾选文件。未实现标签驱动的全项目自动装配规则。 |
| [Blender](https://prism-pipeline.com/docs/latest/plugins/Blender/) | 部分 | 导出相机或几何集合为 USD。可新建或更新受管 USD、Alembic 集合，切换兼容缓存和直接链接库。 | 操作保存的新版本，不直接改活动视窗。复杂库覆盖、绑定和任意导入器未覆盖。 |
| [Houdini](https://prism-pipeline.com/docs/latest/plugins/Houdini/) | 部分 | 支持 Solaris 顶层 LOP 导出。场景构建串接 USD 子层、尺寸和输出。已有场景可改静态兼容参数或增加独立子层。 | 自动搭建不覆盖任意 SOP、DOP、ROP 依赖。没有执行特效模拟。 |
| [USD 编辑与浏览](https://prism-pipeline.com/docs/latest/plugins/USD/) | 部分 | 工作文件和发布文件均可只读查看图元、图层、时间、单位、轴向与合成错误。 | 需要 OpenUSD。未集成三维视口、可编辑图层树和变体编辑。 |
| [Houdini 的 USD 镜头流程](https://prism-pipeline.com/docs/latest/plugins/USD/shot_workflow_houdini/) | 部分 | 以编号 USD 交接。支持新场景子层组合，修正别名根层时间与单位。 | Solaris 导出的是扁平化单文件。没有自动维护整条镜头的分部门主层和资产解析器。 |
| [Media](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 部分 | 图像序列、视频和静帧可同步看帧、循环、划像、叠化、看差值或写帧批注。支持素材缩略图搜索、收藏、标签、选版和关联原片。 | 按同帧率和帧号对齐。支持部分 EXR 的 OCIO 快览。尚无剪辑时间码与在线审片。 |
| [ImageRender、Playblast 和帧表达式](https://prism-pipeline.com/docs/latest/general/State%20Manager/) | 本地可用 | 相机拍屏、编号 MP4、声音、帧号、图像序列、Cycles 分层与灯光通道、Solaris 本机 Karma 渲染。`59-99x5,84` 既可出图也可审片。 | 复杂合成器文件输出、任意 ROP 网络与远程调度不在范围内。 |

## 优先级判断

对街区项目，先使用现有版本把布局相机、代理、特效输出和接收方版本固定下来。若下一步要让打开的工程自动跟随发布，优先补宿主内的引用更新和差异确认。需要多人并行维护同一镜头时，再补队列锁和按工种维护的 USD 主层。

涉及菜单位置、执行范围和检查方法，见 [State Manager 操作说明](STATE_MANAGER.md) 和 [USD 交接](USD_HANDOFF.md)。
