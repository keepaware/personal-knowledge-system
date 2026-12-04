# 个人知识库

用本地网页导入、检索和备份收藏。当前版本使用模拟资料演示，文件导入可独立运行。小红书官方导出和真实数据的覆盖范围仍待验证。

## Windows 从零开始

只想用模拟数据验收时，首次安装后依次使用 **开始本地验收.bat**、**恢复验收.bat**、**打开恢复测试库.bat**。导入和下载备份在网页里完成，脚本负责定位备份、恢复和校验。[双击验收图文步骤](docs/windows-acceptance.md)

```mermaid
flowchart LR
    A["安装 Python 和 Node.js"] --> B["解压项目"]
    B --> C["双击 首次安装.bat"]
    C --> D["双击 启动知识库.bat"]
    D --> E["浏览器中载入演示数据"]
```

1. **准备运行环境。** 安装 Python 3.11 或更新版及 Node.js 22.12 或更新的长期支持版。Python 安装时选择把 Python 加入 PATH，Node.js 安装时保留 npm。装好后关闭之前打开的终端窗口。[Python 官网](https://www.python.org/downloads/windows/) · [Node.js 官网](https://nodejs.org/en/download)
2. **下载并解压项目。** 在 GitHub 仓库页面点击 **Code → Download ZIP**，下载后右键「全部解压」。打开解压后的文件夹，确认能看到 `首次安装.bat` 和 `启动知识库.bat`。建议使用你有写入权限的文件夹。[GitHub 仓库](https://github.com/keepaware/personal-knowledge-system)
3. **只在首次安装或更新代码后**双击 `首次安装.bat`。它会检查版本、创建虚拟环境、安装依赖、构建网页并检查结果。首次安装需要联网。看到「安装完成」后可关闭窗口。
4. **日常打开**双击 `启动知识库.bat`，保留这个窗口。服务通过检查后会打开浏览器。如果浏览器没有自动打开，在同一台电脑的地址栏输入 `http://127.0.0.1:3000`。端口被占用时，脚本会说明原因并退出。
5. **用模拟数据验收。** 点击「载入演示数据」，搜索「习惯」，打开一条笔记。然后进入「备份与恢复」，点击「下载备份 ZIP」。下图是实际应用的模拟资料页面。

![载入演示数据后的收藏库](docs/images/windows-first-run.png)

**停止服务**时，在启动知识库的窗口按 **Ctrl+C**。如果 Windows 询问是否终止批处理，输入 **Y** 再回车。关闭浏览器页面后，服务仍会运行。脚本只在本机 `127.0.0.1` 监听。

| 看到的提示 | 怎么处理 |
| --- | --- |
| 找不到 Python 或 Node.js | 核对第 1 步的安装选项，关掉旧窗口后重试 |
| 网页未构建、依赖缺失 | 重新运行「首次安装」，查看报错阶段和对应提示 |
| 端口 3000 被占用 | 若已经启动知识库，使用原窗口。若属于其他应用，先确认它的用途 |
| 找不到旧数据库或资料目录权限不足 | 查看下方资料目录规则。先保留旧文件，再核对目录和磁盘权限 |

### 数据放在哪里

- 新的 Windows 安装默认使用 `%LOCALAPPDATA%\PersonalKnowledgeSystem\data`。可把这个路径粘贴到文件资源管理器的地址栏。根目录中的 `library.sqlite3` 保存数据库，`blobs` 保存原始文件与媒体，`backups` 保存每次成功导出的备份。
- 如果旧版本已在项目的 `data` 中建库，在同一个项目目录更新后会继续打开旧库。系统不会移动、删除或覆盖旧资料。若把新版另解压到了其他位置，旧库还在原项目，请先从旧版导出备份，再按下方流程恢复。旧目录有文件而找不到数据库时，会明确报错。
- 若希望用 `D:\PersonalKnowledgeData`，建议选择本机的 NTFS 磁盘。在 Windows 开始菜单搜索「编辑账户的环境变量」，新增用户变量 `PKS_DATA_DIR`，值填这个完整路径。重新双击启动脚本。变量优先于自动选择，修改路径只会切换当前打开的库。若已有笔记需要保留，先用下方备份和恢复流程验证新库。
- 在同一电脑上测试新位置时，建议先只导入演示数据。真实导出包、包含个人资料的备份和密钥也放在代码仓库外。忽略规则能拦住常见的资料路径与文件类型，仍应在提交前检查文件清单。请保留默认演示文件中的虚构数据。

### macOS 或 Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 3000
```

用同一台电脑的浏览器访问 `http://127.0.0.1:3000`。新库在用户数据目录中，旧的项目 `data/` 库继续就地使用。可以用绝对路径的 `PKS_DATA_DIR` 指定其他资料目录。

## 导入你已有的文件

网页上选择 CSV、JSON、Markdown 或 ZIP。每个文件上限 128 MiB，ZIP 展开总量上限 512 MiB。请将大批材料按大小拆分。原始输入包按原字节保存在数据目录，重复文件可复用相同存储。批次页面可查看失败原因和重试，重试会跳过已经完成的条目。永久格式错误需修正输入文件的副本，再另开批次导入。

- **JSON** 可使用单个笔记对象、对象列表或 `{"notes": [...]}`。参考 [演示清单](fixtures/demo/notes.json)。字段使用 `title`、`body`、`author`、`platform`、`source_id`、`source_url`、`kind`、`albums`、`status` 和 `status_reason`。收藏 ID 不明确时留空，保持链接原样。
- **CSV** 使用相同字段作为表头，UTF-8 编码。多专辑在同一格用 `|` 分隔。
- **Markdown** 每个文件一篇，可在正文前加用两行 `---` 包裹的 JSON 元数据。没有元数据时使用首个一级标题或文件名。
- **ZIP** 根目录放一份 `notes.json`、`notes.csv` 或 `notes.md`。JSON 的 `assets` 可以通过相对路径关联 ZIP 中的原图和视频。例如 `{"path":"media/photo.jpg","kind":"image"}`。可用 `transcript` 提供已有的字幕或转录。导入会记录本地文件与缺失项，不会下载外链。

照片或视频仅有链接、封面或字幕时，详情会保留已有信息并标明缺失。后续内容解析与清理资格由独立流程处理。

## 备份和恢复

在「备份与恢复」点击「下载备份 ZIP」。应用会在资料目录的 `backups` 留存一个独立文件，浏览器也会下载一份。可把下载的文件再复制到独立备份盘。备份包含真实资料时，仅交给有权限的人。

恢复到一个**尚不存在**的新目录，原库可以继续保留。将文件名和目标路径换成实际值。

```sh
.venv/bin/python -m backend.backup restore "/实际路径/知识库备份.zip" "/实际路径/恢复后的知识库"
```

Windows 使用 `.\.venv\Scripts\python.exe` 替换命令首段。若要换盘，先从旧库导出备份，恢复到新盘上尚不存在的目录。恢复会校验数据库、原始文件和媒体。恢复成功后，先停止应用，再将 `PKS_DATA_DIR` 指向恢复目录启动，核对笔记数量、专辑、历史版本和几张图或几段视频。请保留旧目录。环境变量设置方式如下。

```sh
export PKS_DATA_DIR="/实际路径/恢复后的知识库"
```

```powershell
$env:PKS_DATA_DIR = "D:\知识库\恢复后的知识库"
```

## 开发验证

在项目根目录运行 `python -m unittest discover -s tests -v` 和 `python -m unittest backend.test_backup -v`。前端类型检查包含在 `npm --prefix frontend run build` 中。

[实施决策](docs/implementation.md) · [数据库结构](backend/schema.sql)

## 重跑 15,000 条模拟笔记测试

在项目根目录运行 `python -m scripts.benchmark --report performance.json`，请使用一个尚不存在的报告文件名。脚本会在临时位置生成数据、导入并校验备份恢复，和现有知识库分开。Windows 可以把命令开头的 `python` 换成 `.\.venv\Scripts\python.exe`。

需要单独生成样本时，运行 `python -m scripts.generate_synthetic ./generated-data`，输出目录必须尚不存在。用户收藏和大批量模拟原始数据均不应提交。

[本轮完整性能结果](docs/benchmark-cloud.md) · [原始测量数据](docs/benchmark-cloud.json)
