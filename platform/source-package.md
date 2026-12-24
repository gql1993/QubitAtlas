# SQ-01 平台源码独立复验

源码包按 scripts/source-files.txt 的逐文件清单生成。包内 SOURCE-SHA256SUMS.txt 列出各源码文件的 SHA-256，可在解压根目录使用 sha256sum -c SOURCE-SHA256SUMS.txt 验证。包外 SHA256SUMS.txt 校验压缩包、清单和验证记录。摘要只能核对字节一致性，正式交付应由签发人另行传递可信摘要。

包内含平台源码、静态前端、迁移脚本、测试、依赖声明、CI、部分操作说明、合成夹具和公开 Q3 文件。公开数据许可、来源和原件摘要见 app/v2/rabi_reference/README.md。没有收录原始工程图纸、真实测次、运行数据库、私有附件、工具安装包、环境变量文件和交付输出。测试和 CI 中的示例账号仅供隔离环境使用。

## 从源码重新构建

在解压得到的 platform 目录使用 Python 3.11。建议先建虚拟环境，使用其解释器安装依赖并运行构建。

    python -m pip install -r requirements-dev.txt
    python -I -B -X utf8 scripts/pack_source.py

输出路径为源码根目录的 output/SQ01-implementation/software。遇到新增源码时先人工核查，再将路径加入 scripts/source-files.txt。公开数据和合成夹具另有固定摘要，替换后需独立复核来源。

构建脚本校验每一个归档成员，将包展开到新建临时目录，清除继承的数据库和平台连接设置，使用独立 SQLite 数据库执行 Alembic 迁移。在新目录启动仅监听本机回环地址的服务，验证审计保护、健康状态、存储、页面、合成对象、器件入口和空发布口径，随后关闭并释放临时目录。核验报告写入 verification.json。运行使用现有解释器已安装的依赖，不代表重新离线安装成功或已运行全套回归。

## 手动启动新副本

以下 PowerShell 命令仅在新解压的 platform 目录执行。使用新建的本地数据目录。若该目录已存在，应先确认其用途。正式数据库不使用合成夹具。

    New-Item -ItemType Directory -Path data -ErrorAction Stop
    $env:PLATFORM_DATABASE_URL = "sqlite:///data/clean.db"
    $env:PLATFORM_V2_DATABASE_URL = $env:PLATFORM_DATABASE_URL
    $env:PLATFORM_V2_DATA_DIR = "data"
    python -m alembic upgrade head
    python scripts/seed_v2_demo.py
    python -m uvicorn app.v2.main:app --host 127.0.0.1 --port 8766

使用浏览器打开 http://127.0.0.1:8766/ui/ 。不要把未配置认证的本机服务暴露给其他主机。平台功能、部署边界及专项测试见 quality-evidence.md。
