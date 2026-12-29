# 论文写作工作台

打开 [GitHub Pages 项目页](https://datiancailty.github.io/academic-writing-workbench/)，选择任务、语种和预设，填入材料后复制提示词。页面内置 10 章、43 项原生任务，以及融合选项和两个补充任务。默认只在浏览器中组装文本。

## 离线使用

网页首次加载需要网络。加载后，词库、预览和复制不依赖本机桥、模型或外部脚本。要在断网时重新打开，请保存发布包，直接打开 `web/index.html`。浏览器限制剪贴板时，选中预览内容并按 ⌘C。页面不会自动连接工作台或在线查询文献。

公开站点只用于可公开处理的材料。私密原稿应在受信任的本机副本中离线处理。使用在线引擎时，所选正文和相关提示词会交由会员服务处理，请先确认授权。

## 在 macOS 上准备本机桥

桥使用 Python 3.11 或更高版本的标准库，无需安装 Python 包。新克隆另需 Git。开发构建与回归检查使用 Node.js，建议使用 22 版。请先审查所用版本的源码和许可，在项目根运行以下命令。

1. 新克隆没有上游镜像时，执行 `python3 -B scripts/sync_upstream.py --restore`。该命令只取指定提交，创建本地 `upstream/` 及其独立 Git 元数据。已有文件、目录或链接会阻止恢复。若已有镜像，请直接核对版本，不要覆盖。
2. 仅在首次配置时执行 `mkdir -m 700 .local`。在这个属主专用目录中，用本机安全编辑器准备自己的 `private-terms.txt`，创建时权限为 0600。文件采用 UTF-8，每行一个需拦截的词，规范化后长度 2 至 200 个字符且含字母或汉字，不能有空行、注释或重复项。不要将真实凭据当作词条。缺少有效词表时桥会拒绝启动。
3. 对已审阅、未改动的 Git 克隆执行 `python3 -B scripts/check_public_hygiene.py --init-from-head --staged`。它会核对提交、索引和磁盘内容，扫描后首次生成本机 `.local/public-files.json`，不会替换已有清单。无 Git 元数据的版本快照可使用本人从同一版本保留的可信本机配置；也可先在同版本的干净克隆中按本节生成清单。版本或源码有变更时须重新审阅。
4. 如需联机，先安装支持本项目只读执行参数的官方 Codex CLI，并在本机通过 ChatGPT 会员方式登录。使用自己家目录内、项目外的原始签名可执行文件，文件名为 `codex`，全路径不得经过链接。文件只能有一个硬链接，父目录及程序不得对组或他人开放写权限。先核实官方签名和来源，再用本机工具计算该文件的 SHA-256。
5. 在 `.local/` 内新建权限为 0600 的 `engine-allowlist.json`。JSON 顶层仅含数值为 1 的 `version` 和对象 `codex`。后者仅含 `path` 和 `sha256` 两个字符串，分别填写本机程序的绝对路径和 64 位小写十六进制摘要。不要填入登录资料。桥会核对路径、属主、权限、摘要、macOS 代码签名和会员状态，升级程序后请重新核实。配置不符时该引擎保持禁用，仍可离线复制。

若下载方式丢失了启动器的执行位，先核实文件来源，再运行 `chmod +x '启动论文工作台.command'`。请保留系统的签名、隐私和网络保护。

## 双击启动与审阅

双击根目录的 **启动论文工作台.command**，保持终端窗口在前台。也可在项目根执行 `python3 -B -m bridge --port 8765`。端口被占用时不会停止其他程序。

打开终端显示的[本机地址](http://127.0.0.1:8765/)或[项目页](https://datiancailty.github.io/academic-writing-workbench/)。点击「连接本地桥」，核对端口并输入当前终端的配对码，再点「配对并连接」。配对码只保存在内存中，有效期 30 分钟，绑定首次配对来源，断开后轮换，停桥即失效。不要把配对码写入命令、网址、记录或截图。

浏览器可能询问本地网络访问权限。拒绝后仍可复制提示词。桥只监听 IPv4 回环地址，校验 Host、精确来源、方法、路径和配对状态。默认允许本机端口上的回环来源，以及已部署站点的精确来源 `https://datiancailty.github.io`。预检仅协商浏览器权限。相同 GitHub Pages 主机下的不同项目共享来源，请核对完整项目地址，尤其注意同主机的其他页面。

选择 Codex、核对正文范围并明确授权后才会运行。程序以固定参数在隔离的只读工作目录中运行，提示词通过标准输入传入。不使用前端密钥，不自动切换引擎。Gemini 入口保持禁用。也可以另贴同范围候选稿，只做本地检查。

审阅区显示流式进度、红绿差异和两层检查。请核实数值、引文、限定语及人工待确认项。仅完成且未被阻断的结果可在确认后回填。停止或中断后的候选稿按草稿处理。断桥后保留输入，可继续复制。按 Ctrl+C 或关闭终端即可停桥。

每次运行在本机 `runs/` 的独立子目录中留存原始快照、完整提示词、候选稿与差异、门禁报告、运行元数据。目录和文件权限分别为 0700 和 0600。清空输入、删除历史、断开桥接互相独立。Git 忽略规则不能阻止系统同步，请按材料要求选择存放位置。

## 上游基线与开发检查

感谢 [huh7i5 的 AI-prompts-writing](https://github.com/huh7i5/AI-prompts-writing)。本项目使用其公开词库与任务结构，并在本机调用经核准的检查脚本。基线固定为 `main` 的 `623141028eecee5277430339068b677cd466b808`。来源、完整许可及恢复命令见 [UPSTREAM_SOURCE.json](UPSTREAM_SOURCE.json)。镜像、个人配置和审阅记录均不随仓库或站点分发。

`python3 -B scripts/sync_upstream.py --check` 离线核对基线与覆盖锚点。仅在需要评估新版时显式执行 `python3 -B scripts/sync_upstream.py --pull`，它会把候选输入单独保存在被忽略的本机目录，不改写镜像。用 `--check --candidate` 加返回的候选标识复查。漂移时停用受影响补丁，先核查对应任务和原生预设，再决定是否迁移。

在完成本机准备后，可依次运行以下命令。构建遇到已有且字节不同的成品会停止。发布工作流仅在推送 main 时上传已核对的 `web/`，不会将本机桥发布到服务器。

```sh
python3 -B scripts/check_public_hygiene.py
python3 -B scripts/sync_upstream.py --check
python3 -B scripts/build_static.py
python3 -B scripts/test_development.py
python3 -B scripts/test_static.py
python3 -B -m unittest discover -s bridge/tests -t .
```

## 上游版权与许可

根目录及网页目录保留完整 MIT 许可。以下文本源自上游。

```text
MIT License

Copyright (c) 2026 huh7i5

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
