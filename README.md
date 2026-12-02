# Agent-Kit

我的 Claude Code、Codex 和 Antigravity CLI（agy）配置：全局指令、skills 和客户端偏好，一条命令装到本机。

| 内容 | 位置 |
| --- | --- |
| 全局指令 | `instructions.md` |
| skills | `skills/`；第三方的放在 `vendor/skills/` |
| CC 偏好 | `claude/` |
| Codex 偏好 | `codex` |
| agy 偏好 | `agy/` |
| 网关适配 | `gateways/` |
| CC、Codex 安装和更新 | `update.sh`、`update.ps1` |

## 安装

需要 Python 3.9 或以上。第一次运行会在仓库里建 `.venv` 并下载依赖。

```sh
./install.sh            # Claude Code、Codex 和 agy 都装
./install.sh codex      # 只装其中一个
./install.sh --copy     # 复制文件而不是链接，装完可以删掉仓库
```

装完之后：

- `CLAUDE.md`、`AGENTS.md` 和各个 skill 都链接到仓库，改仓库里的文件立即生效，增删 skill 后再运行一次安装。
  用 `--copy` 时是复制进去的：重装会用仓库内容覆盖它们，在上面做的修改留在那次安装的备份里。
- agy 的全局指令装在 `~/.gemini/AGENTS.md`，skill 装在 `~/.gemini/config/skills/`，agy 的命令行、App 和 IDE
  都从这两处读。
- 客户端的 `skills` 目录里只留仓库的 skill。客户端自带的不动，也就是以点开头的条目（如 Codex 的 `.system`）
  和 Claude Code 的 `synced`。
- firecrawl 的 3 个 skill 只在装了 `firecrawl` 命令时安装。没装时安装器会给出安装命令，装好后再运行一次即可。
- `settings.json`、`config.toml` 只写入仓库里指定的字段，模型、MCP 等其他设置和登录都不动。
- 每次安装只改和仓库不一致的地方。改之前，把要改的文件、链接和 skill 原样存进
  `<客户端目录>/.agent-kit/backups/<时间>/`，每个客户端保留最近 10 份，装完列出改了哪些路径。
  没有要改的就什么都不写，也不新增备份。

客户端目录默认是 `~/.claude`、`~/.codex` 和 `~/.gemini`。设置了 `CLAUDE_CONFIG_DIR`、`CODEX_HOME` 时，
前两个以它们为准；agy 的目录不能改。

### Windows

只处理 Codex。先以管理员身份启动 PowerShell，进入仓库目录再运行；加 `-Copy` 或开启了开发者模式时，
普通身份也可以。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Copy
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Gateway magpie
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Gateway codexmanager -CmKey '你的网关 key'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -Restore
```

## 使用网关

```sh
./install.sh --gateway magpie
./install.sh codex --gateway codexmanager --cm-key '你的网关 key'
```

网关只在偏好之外额外写配置，指令和 skill 照常安装：

- [CodexManager](gateways/codexmanager/README.md)：把 Codex 接到本机的 CodexManager 网关，写入 `cm` 提供方和网关 key。
- [Magpie](gateways/magpie/README.md)：不额外写配置。装完后 Magpie 会识别装好的指令和 skill，询问是否交给它管理。

换一种方式就直接用新的方式重装，上一个网关写的配置会自动撤掉，CodexManager 替换过的登录也会换回来。

## 撤销

```sh
./install.sh -r
```

撤销最近一次安装：把那次的备份换回去，只动那次安装涉及的客户端。换下来的东西存成新的一份备份顶替它，
所以再运行一次就又换回来。换回的是整个文件，装完之后你或客户端在这些文件里改过的内容，留在换下来的那份备份里。

更早的备份按客户端目录的结构存放，链接和权限保持原样，可以直接 `diff` 或拷出需要的文件；备份里的 `absent`
列出当时还不存在的路径。用 `--copy` 装完又删掉了仓库的话，重新克隆一份再撤销。

## 状态栏

偏好里已经配好 claude-hud 状态栏，插件本身每台机器装一次，需要 Node.js：

```sh
claude plugin marketplace add jarrodwatts/claude-hud
claude plugin install claude-hud@claude-hud
```

agy 的状态栏用 [agy-powerline](https://github.com/wassim-azi/agy-powerline)，样式写在
`agy/agy-powerline/statusline.config.json`，调成了接近 claude-hud 的样子。它本身每台机器装一次，需要 Node.js 20
或以上：

```sh
AGY_POWERLINE_HOME="$HOME/.gemini/agy-powerline" npx -y agy-powerline init --yes
```

- 它把 `statusLine` 写进 agy 的 `settings.json`，命令里是当时 node 的绝对路径，换了 node 版本要重新运行一次。
- 升级、打开它的编辑器等其他命令也要带上同样的 `AGY_POWERLINE_HOME`，不然它会在 `~/.agy-powerline` 另装一份。
- 进度条靠它没写进文档的 `compact` 选项缩成 12 格，哪天新版本不认了，会变回 25 格。

## 安装或更新 Claude Code、Codex 本身

```sh
./update.sh --port 7897             # 两个都处理
./update.sh --port 7897 codex
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\update.ps1 -Port 7897
```

通过官方安装器更新到最新版，没装的直接装上。大文件分片并发下载，中断后重跑会续传，不会因为网速慢
被官方安装器的超时打断。`--port` 必须指定：所有请求都走 `http://127.0.0.1:端口` 的代理，
环境变量和系统里的代理设置都不生效。macOS/Linux 需要 curl 7.71 或以上。

agy 用它自带的 `agy update` 更新。

## 开发

- 安装逻辑都在 `preferences.py`。网关适配放在 `gateways/<名称>/`，包括 `gateway.json` 和可选的 `adapter.py`；
  `adapter.py` 用 `prepare` 规划用这个网关安装时要写的字段和文件，用 `release` 规划不再用它时要放回的文件，
  写入由安装器统一完成，写之前先备份。
- `install.sh` 保持 Bash 3.2 兼容。`update.sh` 用 POSIX sh，因为它要在同一个 shell 里加载官方 Codex 安装器。
  `install.ps1`、`update.ps1` 保持 ASCII 和 Windows PowerShell 5.1 兼容。
- `.gitignore` 是白名单，新增顶层文件要放行。
- skill 的调用策略同时写在 `SKILL.md` 和 `agents/openai.yaml` 里。
- 更新 `vendor/skills/firecrawl` 时保留固定的 CLI 版本和 `--skip-skills`；版本变了，同步 `preferences.py`
  里的 `FIRECRAWL_SETUP`。
- 测试都在临时目录里运行，不碰真实配置。agy 的目录只由 `HOME` 决定，所以安装测试也把 `HOME` 换成临时目录。
  安装测试会从 PyPI 下载一次 tomlkit 的 wheel，更新测试不联网：

  ```sh
  bash tests/install.sh
  bash tests/update.sh
  ```

  Windows 上对应 `tests/install.ps1` 和 `tests/update.ps1`。
- 真实配置目录的安装和撤销，只在用户要求时执行。
