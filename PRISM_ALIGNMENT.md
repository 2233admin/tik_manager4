# 镜头工作流对照

| 参考操作 | 在本版怎么做 | 限制 |
| --- | --- | --- |
| [工作文件](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 在原项目树选资产或镜头，按工种、版本、备注查文件。可拖入、建场景、跳回原生版本栏。 | 复杂资产操作使用 Tik 原有工种和版本界面。 |
| [发布文件](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 按文件类型筛最新发布，指定版接收，定位原生导入器。 | 接收步骤只处理单文件。 |
| [媒体](https://prism-pipeline.com/docs/latest/general/Project%20Browser/) | 缩略图、收藏、标签、原片对齐、划像、叠化、差值、帧批注、EXR 通道和出图来源。跨镜头播放列表可按帧写意见，并回到媒体版本。 | 本地审片，预览静音。未接在线审片或媒体 Master。 |
| [剪辑交换](https://prism-pipeline.com/docs/latest/plugins/Blender/) | 读写 OTIO、直切、裁切、空段、时间码、音视频轨和图像序列。可进出 Blender 新剪辑场景。 | 多轨保留同步，单轨另存后可剪。变速、嵌套和转场先在剪辑软件处理。 |
| [素材库](https://prism-pipeline.com/docs/latest/plugins/Libraries/) | 项目库版本、标签和个人收藏，共享目录只读挂载，拖放、工作登记及宿主导入和引用。 | 文件级管理，依赖目录需另行维护。 |
| [任务分派](https://prism-pipeline.com/docs/latest/plugins/Project%20Management/) | 以 Tik 任务和工种为单位，指定用户、时间、状态、筛选逾期和查看历史。 | 沿用 Commons 身份和现有外部平台入口，无外部排期回写。 |
| [项目设置](https://prism-pipeline.com/docs/latest/general/settings/project/) | 选工种，设帧率、分辨率、帧段、预留。已保存场景可按版本核对。 | 处理磁盘版本，活动工程需要先保存。 |
| [路径规则](https://prism-pipeline.com/docs/latest/general/folderStructure/) | 配置工作后缀、接收路径、组装、缓存、出图和审片目录。 | 工作目录和版本号沿用 Tik。 |
| [State Manager](https://prism-pipeline.com/docs/latest/general/State%20Manager/) | 工作版本独立导入和导出树，支持分组、启停、排序、预检、执行、继承及宿主内快照。项目交接队列独立保留。 | 在 Blender 和 Houdini 主动写入快照后由用户保存。导入或更新当前场景引用需明确选择。 |
| [拍屏和渲染](https://prism-pipeline.com/docs/latest/general/State%20Manager/) | 支持帧表达式、按层出图、编号 MP4、连续帧音频和本机渲染。 | 未接入农场。 |
| [Blender](https://prism-pipeline.com/docs/latest/plugins/Blender/) | 导出相机和集合。建场景，更新受管集合、兼容缓存和直接链接库。 | 不自动替换任意绑定和库覆盖。 |
| [Houdini](https://prism-pipeline.com/docs/latest/plugins/Houdini/) | Solaris 节点导出、子层组装、静态参数更新和本机 Karma 出图。 | 未通用化任意 SOP、DOP、ROP 网络。 |
| [USD](https://prism-pipeline.com/docs/latest/plugins/USD/) | 工种分层，锁定发布编号，检查依赖和相机，回退组装，导出可移交的 ZIP。 | 结构浏览只读。变体、材质覆盖和跨项目资产解析由宿主处理。 |

[操作说明](STATE_MANAGER.md) · [宿主与测试](USD_HANDOFF.md)
