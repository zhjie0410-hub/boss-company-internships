# BOSS 公司定向实习筛选

[![检查与打包](https://github.com/zhjie0410-hub/boss-company-internships/actions/workflows/ci.yml/badge.svg)](https://github.com/zhjie0410-hub/boss-company-internships/actions/workflows/ci.yml)

按企业编号进入指定公司的招聘页，翻页查找全国实习岗位，复核职位详情，生成可在本机打开的 HTML 报告。默认只预览。真实模式只尝试点击目标岗位的“立即沟通”，不会另发自定义消息或简历附件。沟通成功不能证明对方已收到简历。

**开始前请遵守平台规则，只在获准的范围内使用自己的账号。** 登录过期时程序等待本人操作，安全验证和平台限额会中止任务。请勿尝试跳过平台验证。

## 快速开始

使用 Python 3.11 至 3.13，在仓库目录执行。无需运行旧面板，也无需配置 API 密钥。下面的命令适用于已激活的 Python 虚拟环境。

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python -B manage.py init
```

首次初始化会在用户主目录下建立 `.boss-company-internships`，显示私人配置文件的位置。需要更换目录时，在初始化之前设置 `BOSS_HOME`，并让所有命令使用同一路径。私人数据必须保存在仓库之外。重复初始化会保留原文件，缺少历史库时应从备份恢复。

编辑私人目录里的 `config.json`。仓库中的 [配置示例](config.example.json) 使用虚构公司，示例编号不能运行。

| 字段 | 如何填写 |
| --- | --- |
| `companies` 和 `brand_ids` | 逐家填写公司名称与唯一编号。打开官网公司页，取网址 `/gongsi/<编号>.html` 中的编号。勿填完整网址。 |
| `aliases` | 同一家公司的页面名称变体。没有别名时填 `{}`。 |
| `keywords` 和 `exclude_roles` | 标题至少命中一个目标词，出现排除词就跳过。另行核实实习性质、公司和薪资。 |
| `salary_min_daily` 和 `salary_tolerance` | 最低日薪至少 200 元。容差为 0 至 20 元，只对区间下限生效，面议、月薪和未知单位跳过。 |
| `company_size_min` | 员工数下限至少 1000，无法确认规模的岗位跳过。 |
| `pages` 和 `details_per_company` | 每家公司每轮最多读取 1 至 10 页，复核 1 至 50 个新岗位。 |
| `per_run` 和 `per_day` | 示例为 1 和 5。每轮及连续三小时最多 5 个，每个自然日最多 40 个。 |
| `enabled` 和 `headless` | 默认均为 `false`。前者允许后续启用真实模式，后者控制预览和定时任务是否显示浏览器。 |

```sh
python -B manage.py login
python -B boss_auto.py preview
python -B manage.py status
```

`login` 会检查专用 Chromium 的登录状态。若需要登录，请在该窗口使用微信扫描 BOSS 官网当前显示的二维码，或选择验证码登录。程序最多等待 5 分钟，自动确认登录结果，无需按回车。显式执行 `login` 会撤销之前的启用记录，需重新预览和启用。检查私人目录中的 `预览记录.html`。不带参数运行 `boss_auto.py` 也只预览。若公司编号、名称或页面结构不符，先检查报告中的原因。

## 启用、暂停与恢复

只有希望主动联系招聘方时，才将私人配置的 `enabled` 改为 `true`，用该配置重新预览并核实范围，然后运行 `python -B manage.py arm`。这条命令只允许以后执行真实任务，不会立即发送消息。配置发生变化后须重新预览和启用。

| 操作 | 命令 |
| --- | --- |
| 执行一轮，可能发起真实沟通 | `python -B boss_auto.py scheduled` |
| 暂停后续沟通 | `python -B manage.py pause` |
| 查看启用状态及待核实数量 | `python -B manage.py status` |
| 恢复手动暂停 | 核对配置后运行 `python -B manage.py arm` |
| 任务等待登录 | 在原窗口登录，5 分钟内确认可自动继续。超时后先停止，下一轮复核登录状态。 |
| 无界面运行时掉线、遇到验证或已尝试沟通后掉线 | 手动处理后重新执行 `login`、`preview`、`arm`。当日额度用完无法提前恢复。 |

每轮先核对目标公司和岗位，再按评分排序。点击前会重新核实岗位、公司编号、城市和薪资，写入 SQLite 预留记录，并检查暂停状态。缺少回执时最多只读复核一次。仍无法确认就停止本轮，将该岗位标为待核实，保留名额且不自动重试。已发出的请求无法撤回。

`自动投递记录.html`、`reports/` 和运行日志仅供本机查看。去重和限额依赖同一份 `state.db`、`定向记录.db`，无法统计未同步的手机操作。请勿同时在两台机器运行同一账号。

## 可选的 PushPlus 提醒

只在自己的运行主机上配置，先执行 `python -B manage.py init`。Windows 可使用 `python -m pip install pywin32` 和 `python -B boss_notify.py setup`，在隐藏输入提示中填入自己的推送密钥。程序使用当前 Windows 用户的 DPAPI 加密保存在私人目录。其他环境可以由主机的凭据管理工具向任务进程提供 `PUSHPLUS_TOKEN` 环境变量。不要写进仓库、服务文件、公开日志或命令行参数。

执行 `python -B boss_notify.py test` 可发送一条独立的测试提醒，不会访问招聘页面。[PushPlus 返回 200 表示已受理](https://www.pushplus.plus/doc/guide/api.html)，最终送达请在接收端确认。未配置时默认关闭，GitHub Actions 禁止调用推送接口。

首次需要登录及真实调度遇到登录失效、安全验证、访问受限、平台额度用完、沟通结果待核实、公司页读取失败、超时或运行异常时会通知。只发送时间、固定的事件说明和处理建议，不转发登录二维码、验证码、网页内容、截图或原始异常。请在运行主机上自行完成验证。预览、已暂停的例行跳过和无异常完成均不发提醒。最近一条通知未获受理时，下次非手动暂停调度可在 12 小时内补发一次，不会因此重复沟通。

有界面定时任务在本轮首次出现普通登录过期且尚未预留沟通名额时，会等待本人操作。连续两次确认登录后，程序检查启用状态和配置，丢弃旧候选，从公司页重新筛选。每轮最多自动恢复一次。超时后仅普通登录暂停允许下一轮复核，手动暂停、配置变化、安全限制或沟通后中断都不会自动恢复。

## 电脑关机后运行

需要另一台持续开机、联网且由本人控制的主机。GitHub Actions 用于代码检查和打包。托管任务结束后运行环境会被回收，无法继承本机登录状态。请参阅 [GitHub 托管运行器说明](https://docs.github.com/en/actions/how-tos/manage-runners/github-hosted-runners/use-github-hosted-runners) 和 [Actions 使用条款](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features#actions)。

Linux 主机可使用 [systemd 定时器](deploy/boss-internships.timer)。示例每天北京时间 02:32 起每三小时运行一次，关机期间不补跑。用户级服务需要用户管理器持续运行。没有图形界面的服务器需要先准备可由本人操作的安全桌面进行首次登录。登录后可将 `headless` 调为 `true`，在相同环境中预览通过后再启用。

1. 将源码放在 `~/boss-company-internships`，在该目录执行 `python3 -m venv ~/.venvs/boss-internships` 和 `. ~/.venvs/boss-internships/bin/activate`，再按快速开始安装依赖。Linux 缺少 Chromium 系统依赖时参阅 [Playwright 安装说明](https://playwright.dev/python/docs/browsers#install-system-dependencies)。
2. 如果已有运行实例，先暂停旧任务并等本轮退出。通过私密渠道迁移私人配置和两份数据库的一致备份。只在目标机手动登录，不复制浏览器目录、启用标记或会话。保持时区一致。
3. 确认私人目录使用默认路径，预览并核实报告，明确启用后再安装定时器。自定义路径时一并修改 [服务文件](deploy/boss-internships.service)。

```sh
mkdir -p ~/.config/systemd/user
cp deploy/boss-internships.service deploy/boss-internships.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now boss-internships.timer
systemctl --user list-timers boss-internships.timer
```

停用时运行 `python -B manage.py pause` 和 `systemctl --user disable --now boss-internships.timer`。Windows 可用任务计划程序以同一用户每三小时运行虚拟环境的 Python，参数为 `-B boss_auto.py scheduled`，起始目录设为项目根目录。

## 发布前检查

```sh
python -X utf8 -B -m unittest discover -s tests -v
python -X utf8 -B preflight.py
```

测试只用模拟页面和临时数据库。请在干净的源码目录运行自检，虚拟环境放在外部。[发布清单](deploy.spec.yaml) 采用 JSON 兼容的 YAML，逐个文件列出允许发布的内容。检查器会拒绝未列明的文件、登录态、缓存、数据库、可疑凭据与超过 20 MiB 的文件。自动检查仍需配合人工复核。

[GitHub 工作流](.github/workflows/ci.yml) 只请求仓库内容的读取权限，无需配置 Secrets。主分支推送或手动触发时，检查源码、验证依赖、执行离线测试并生成源码包。拉取请求只运行检查。不要将个人配置、简历、登录状态或投递报告提交到仓库、工作流日志、工件或公开网页。
