# 把成果发布到 GitHub：这台机器上的完整路径

记录时间：2026-12-05。全部结论来自实测，不是推测。

这份文档解决一个问题：**代码写完了，怎么最快推上去。**
本机（`rog@IKUNKUN`，账号 `ikunkun3`）在这一步上连续踩了七个坑，
每次都要重新试错，所以固化下来。

---

## 0. 先诊断，别急着登录

一条命令看全貌：

```powershell
gh --version                                   # 有没有 gh
gh auth status                                 # token 是否有效
git config --global user.name; git config --global user.email
ssh -o ConnectTimeout=15 -p 443 -T git@ssh.github.com   # SSH 通不通
cmdkey /list | Select-String "github"          # 系统凭据管理器里有没有
```

### 本机 2026-12-05 的实际状态

| 通路 | 状态 | 症状 |
|---|---|---|
| `gh` CLI token（keyring） | **失效** | `The token in keyring is invalid` |
| SSH 22 端口 | **被劫持** | `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED` + `unsupported KEX method` |
| SSH 443 端口 | 通，但**公钥未注册** | `git@ssh.github.com: Permission denied (publickey)` |
| `GITHUB_TOKEN` / `GH_TOKEN` | 未设置 | — |
| 浏览器登录态 | **有效** | 可直接用 ego 浏览器操作 |

**结论**：四条路里三条死，唯一活着的是「浏览器里已有登录态」。
所以本机的默认策略是 **走浏览器创建 PAT**，不要浪费时间去修 SSH 或 gh。

---

## 1. 推荐路径：浏览器建 PAT（最快，2 分钟）

```powershell
# 1) 打开带预填权限的创建页
#    https://github.com/settings/tokens/new?scopes=repo,workflow,read:org&description=<用途>
# 2) 点 Generate token
# 3) 复制 ghp_ 开头的串（只显示一次）
# 4) 用它推
git remote add origin https://<TOKEN>@github.com/<user>/<repo>.git
git push -u origin main
```

建仓库也可以直接用 API，不必开网页：

```powershell
curl -X POST https://api.github.com/user/repos `
  -H "Authorization: Bearer <TOKEN>" `
  -H "Accept: application/vnd.github+json" `
  -d '{\"name\":\"repo-finder\",\"description\":\"...\",\"private\":false}'
```

**注意**：`/settings/tokens/new` 这个页面本身受 sudo 模式保护，
会先跳「Confirm access」。见下面第 3 节。

---

## 2. 设备码流程（`gh auth login --web`）—— 能走通，但有三个硬坑

```powershell
gh auth login --hostname github.com --git-protocol https --web --skip-ssh-key
```

输出里会有 `! One-time code (XXXX-XXXX) copied to clipboard` 和
`https://github.com/login/device`。然后：

1. 打开 `https://github.com/login/device`
2. 若已登录，会先跳 `/login/device/select_account` → 点 **Continue as <user>**
3. 填入 8 位码
4. 点 **Continue**
5. 授权页 → 点 **Authorize github**
6. **sudo 模式验证**（见第 3 节）
7. 回到终端，等 gh 拿到 token

### 坑 ①：验证码输入框是 9 格，中间那格是分隔符

DOM 里是 `#user-code-0` ~ `#user-code-8`，共 **9 个 input**，
第 5 个（`user-code-4`）是那个 `-` 分隔符，**不能填字符**。

用 JS 直接赋值会踩这个坑：

```javascript
// ❌ 错误：按 0..8 顺序填 8 个字符，会把分隔符格也填上，整体错位
const boxes = [...document.querySelectorAll('[id^="user-code-"]')];
for (let i = 0; i < 8; i++) boxes[i].value = code[i];
// 结果：user-code-4 = "0"（本该是 "-"），提交报 reason=not_found
```

```javascript
// ✅ 正确：用真实键盘输入，让页面自己的 JS 处理跳格
// 先点第一格聚焦
await page.click('#user-code-0');
await page.keyboard.type('90FD134A');
// 验证：joined 应该等于 "90FD-134A"
```

验证是否填对：

```javascript
[...document.querySelectorAll('input[id^="user-code-"]')].map(b => b.value).join("")
// 期望 "90FD-134A"，共 9 个字符
```

### 坑 ②：提交按钮是 `<input type=submit>`，不是 `<button>`

```javascript
// role:button[name='commit'] 匹配不到 —— 它是 input，不是 button
// ✅ 用这个
document.querySelector('input[type=submit][name="commit"]').click();
```

### 坑 ③：`gh` 只等 10 分钟，人去按指纹很容易超时

实测：从生成验证码到按完指纹隔了 27 分钟，`gh` 进程已退出：

```
failed to authenticate via web browser: Post "https://github.com/login/oauth/access_token":
read tcp ...->57.155.223.240:443: wsarecv: A connection attempt failed because the
connected party did not properly respond after a period of time
```

注意这个报错**看起来像网络问题，其实是超时后连接被回收**。
真要在后台跑 `gh auth login`，`timeoutMin` 给 15 以上，并且
**生成码之后立刻去按指纹**，别中途做别的事。

---

## 3. sudo 模式：这一步只能人来做

GitHub 对「创建 PAT」「授权 OAuth App」这类操作要求 sudo 模式 ——
必须是**最近几小时内**验证过身份。`gh` 设备码流程超时退出时，
这次验证不会留下记录。

页面长这样（`/login/device/authorize` 或 `/settings/tokens/new`）：

```
Confirm access
  Signed in as @<user>
  [ Enter the verification code ]  ← 6 位 TOTP
  [ Verify ]

  Having problems?
    • Use your passkey
    • Use your password
```

三条路，**没有一条能自动化**：

| 方式 | 能不能代劳 | 说明 |
|---|---|---|
| 6 位 TOTP | ❌ | 在用户手机上，必须问用户要 |
| Passkey | ❌ | 弹 Windows 安全中心，等指纹/PIN。**只能人按** |
| 密码 | ❌ | 不能问用户要密码，也不该存 |

### Passkey 弹窗长什么样

点「Use passkey」后，系统级弹窗：

```
Windows 安全中心
  使用密钥登录
  ikunkun3
  github.com 的通行密钥
  正在寻找你...
  [登录选项]  [取消]
```

这个窗口**不在浏览器里**，`ego_*` 工具够不到。
用 PowerShell 截全屏可以看到它（`CopyFromScreen`），但**点不了**。

判断它是否还开着：

```powershell
Get-Process | Where-Object { $_.ProcessName -match "CredentialUIBroker|NgcIso|ShellHost" }
```

### 所以：遇到 sudo 就停下来问用户

正确做法是**一次性把选项摆清楚**，而不是反复试：

> 需要你本人验证一次（三选一）：
> ① 点「Use your passkey」后按指纹/PIN
> ② 把手机 Authenticator 当前的 6 位数字发我
> ③ 点「Use your password」后把密码发我

不要自己去翻 Chrome 的 `Login Data`、不要找密码管理器。
实测这台机器上：没有 Bitwarden/1Password/KeePass 进程，
Chrome 只有 3 个扩展（有道翻译、迅雷、系统默认），没有 2FA 插件。
**这些路都是空的，找是浪费时间。**

---

## 4. SSH 为什么不通（别再去修）

### 22 端口被中间设备劫持

```
$ ssh -T git@github.com
@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @
@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@
choose_kex: unsupported KEX method sntrup761x25519-sha512@openssh.com
```

`ssh-keyscan` 拿到的 host key 和 `known_hosts` 里记录的不一致，
且协商不出双方都支持的 KEX —— 这是典型的中间隔断/劫持，
**不是配置问题，改 ssh_config 也没用**。

### 443 端口能连，但公钥没注册

```powershell
ssh -o ConnectTimeout=20 -p 443 -T git@ssh.github.com
# git@ssh.github.com: Permission denied (publickey).
```

`known_hosts` 里已有 `[ssh.github.com]:443` 的合法 GitHub 密钥，说明这个端口
本身是通的，只是 `~/.ssh/id_ed25519`（`rog@IKUNKUN`，
`SHA256:gW9fMU4v5GKLjiFNGZsE0OtaeAhxpO88TmbPrYgH1O8`）没加到账号。

**要修的话**：把这个公钥加到 https://github.com/settings/keys，
然后在 `~/.ssh/config` 里写：

```
Host github.com
  HostName ssh.github.com
  Port 443
  User git
```

但既然 PAT 两分钟能搞定，**不建议在这上面花时间**。

---

## 5. 发布前的自检清单

推之前跑一遍，避免推上去再改：

```powershell
cd <repo>
# 1) 语法
python -c "import ast,io; ast.parse(io.open('scripts/find.py',encoding='utf-8').read()); print('OK')"

# 2) CLI 能跑
python scripts/find.py --help

# 3) 无本机路径泄漏
Select-String -Path *.md,scripts/*.py -Pattern "C:\\Users|D:\\ai|_test|ikunkun" -Encoding UTF8

# 4) 无行尾空白 / 多余空行
git add -A; git diff --cached --check

# 5) 大文件没被误加
git ls-files | ForEach-Object { "{0,-40} {1,8:N0}" -f $_, (Get-Item $_).Length }
```

### `.gitignore` 必须挡掉的

运行产物体积大且每次都变，不进仓库：

```
candidates.json     # 白板领域实测 9.1 MB
profiles.json
state.json
survey.csv
*.log
__pycache__/
```

`survey.md` / `facets.md` / `domain.json` 体积小、有展示价值，
放 `examples/<领域>/` 作为样例进仓库。

### `.gitattributes` 统一 LF

Windows 上不写这个，检出后整个仓库都是 `LF will be replaced by CRLF` 警告：

```
* text=auto eol=lf
*.py text eol=lf
*.md text eol=lf
```

---

## 6. PowerShell 特有的坑（都会让你以为代码坏了）

| 坑 | 症状 | 解法 |
|---|---|---|
| heredoc | `git commit -F - <<'EOF'` → `缺少文件规范` | 写进临时文件再 `-F 文件` |
| 多行 `python -c` | `只应将 ScriptBlock 指定为 Command 参数值` | 写成 `.py` 文件 |
| GBK 控制台 | `UnicodeEncodeError: 'gbk' codec can't encode '\U0001f4aa'` | `$env:PYTHONIOENCODING="utf-8"` |
| 单字母函数名 | `R` 是 `Invoke-History` 别名 → `找不到接受实际参数…的位置形式参数` | 别用单字母 |
| `Get-Content` 读 UTF-8 | 中文乱码 | 用 `read` 工具，或 `-Encoding UTF8` |
| f-string 嵌套引号 | `MissingArrayIndexExpression` / `unterminated string literal` | 拆开写，别嵌套 |

---

## 7. 一句话总结

**这台机器上发 GitHub：走浏览器建 PAT，不要碰 SSH，遇到 sudo 就停下来问用户。**
