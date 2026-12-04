# 个人知识库

用本地网页导入、检索和备份收藏。当前版本使用模拟资料演示，文件导入可独立运行。小红书官方导出和真实数据的覆盖范围仍待验证。

## 本机启动

准备 Python 3.11 或更新版本、Node.js 22.12 或更新的 LTS 版本。在项目根目录打开终端。

**macOS 或 Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 3000
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.app:app --host 127.0.0.1 --port 3000
```

看到服务启动提示后，在**同一台电脑**的浏览器打开 `http://127.0.0.1:3000`。点「载入演示数据」，然后打开一条笔记或搜索「习惯」。关闭终端或按 Ctrl+C 可停止应用。再次启动只需执行上面的最后一行。

应用默认将数据库和原始文件保存在项目下的 `data/`，也可以通过 `PKS_DATA_DIR` 环境变量选择项目外的本机目录。真实资料请使用本机的独立目录。应用首次启动需要可写磁盘空间。保留正常启动命令中的 `127.0.0.1`，本版按单用户本地使用设计。

## 导入你已有的文件

网页上选择 CSV、JSON、Markdown 或 ZIP。每个文件上限 128 MiB，ZIP 展开总量上限 512 MiB。请将大批材料按大小拆分。原始输入包按原字节保存在数据目录，重复文件可复用相同存储。批次页面可查看失败原因和重试，重试会跳过已经完成的条目。永久格式错误需修正输入文件的副本，再另开批次导入。

- **JSON** 可使用单个笔记对象、对象列表或 `{"notes": [...]}`。参考 [演示清单](fixtures/demo/notes.json)。字段使用 `title`、`body`、`author`、`platform`、`source_id`、`source_url`、`kind`、`albums`、`status` 和 `status_reason`。收藏 ID 不明确时留空，保持链接原样。
- **CSV** 使用相同字段作为表头，UTF-8 编码。多专辑在同一格用 `|` 分隔。
- **Markdown** 每个文件一篇，可在正文前加用两行 `---` 包裹的 JSON 元数据。没有元数据时使用首个一级标题或文件名。
- **ZIP** 根目录放一份 `notes.json`、`notes.csv` 或 `notes.md`。JSON 的 `assets` 可以通过相对路径关联 ZIP 中的原图和视频。例如 `{"path":"media/photo.jpg","kind":"image"}`。可用 `transcript` 提供已有的字幕或转录。导入会记录本地文件与缺失项，不会下载外链。

照片或视频仅有链接、封面或字幕时，详情会保留已有信息并标明缺失。后续内容解析与清理资格由独立流程处理。

## 备份和恢复

在「备份与恢复」下载完整备份，另存在你信任的备份盘。备份包含真实资料时，仅交给有权限的人。

恢复到一个**尚不存在**的新目录，原库可以继续保留。将文件名和目标路径换成实际值。

```sh
.venv/bin/python -m backend.backup restore "/实际路径/知识库备份.zip" "/实际路径/恢复后的知识库"
```

Windows 使用 `.\.venv\Scripts\python.exe` 替换命令首段。恢复成功后，先停止应用，再将 `PKS_DATA_DIR` 指向恢复目录启动，核对数量、专辑、正文和图片。环境变量设置方式如下。

```sh
export PKS_DATA_DIR="/实际路径/恢复后的知识库"
```

```powershell
$env:PKS_DATA_DIR = "D:\知识库\恢复后的知识库"
```

## 开发验证

在项目根目录运行 `python -m unittest discover -s tests -v` 和 `python -m unittest backend.test_backup -v`。前端类型检查包含在 `npm --prefix frontend run build` 中。

[实施决策](docs/implementation.md) · [数据库结构](backend/schema.sql)
