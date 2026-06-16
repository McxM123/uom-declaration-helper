# UoM 快速申报自动化系统

## 项目结构

```
uom_auto/
├── config/
│   └── config.json          # 接口配置与请求模板
├── src/
│   ├── __init__.py
│   ├── crypto_utils.py      # AES-256-GCM 加密与机器绑定
│   ├── db.py                # SQLite 用户凭证持久化（多用户）
│   ├── config_manager.py    # config.json 读写与抓包导入
│   ├── network.py           # HTTP 客户端（验证码/登录/申报/查询）
│   ├── apply_service.py     # 申报业务：日期校验、冲突检测、组装报文
│   ├── capture_adapter.py   # Fiddler/Charles 抓包文本解析器
│   ├── logger.py            # 日志（控制台 + 滚动文件）
│   ├── gui.py               # Tkinter 图形界面
│   └── script_mode.py       # 无界面脚本模式
├── tests/                   # pytest 单元测试
├── main.py                  # 统一入口（GUI / Script）
├── setup.py                 # pip 安装配置
├── build.py                 # PyInstaller 一键打包
├── installer.iss            # Inno Setup 安装程序脚本
├── requirements.txt
└── README.md
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 运行图形界面

```bash
python main.py
```

### 3. 运行脚本模式

```bash
# 使用默认配置
python main.py --script

# 指定用户、日期、时间
python main.py --script --user-index 0 --date 2025-07-15 --time 14:30
```

## 核心功能

- **登录与持久化**：手机号 + 图形验证码 + 短信验证码登录；token 加密存入 SQLite；支持多用户切换。
- **申报业务**：仅允许预约未来第 3–7 天；提交前自动调用查询接口做冲突检测。
- **双模式**：GUI 模式用于配置和可视化操作；脚本模式用于计划任务或一键执行。
- **抓包适配**：提供 `import_capture(path)` 将 Fiddler/Charles 导出文本解析并写入 `config.json`。
- **安全**：本地凭证使用 AES-256-GCM 加密，密钥由机器 SID + 口令派生，防止数据库被拷贝到其他机器使用。

## 测试

```bash
python -m pytest tests/ -v --cov=src --cov-report=html --html=report.html
```

## 打包

```bash
python build.py
```

生成 `dist/UoM_GUI.exe` 与 `dist/UoM_Script.exe`。

## 安装程序

使用 Inno Setup 编译 `installer.iss`，生成 `UoM-Setup-x64.exe`。
