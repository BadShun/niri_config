# Niri 桌面配置

这套配置包含「暮色山峦」壁纸、Waybar 状态栏、Rofi 毛玻璃启动器、Alacritty 终端、Niri 快捷键面板，以及 Fcitx5 和 Rime 中文输入。

## 在新电脑上使用

在 Fedora 上运行这两条脚本。第一条通过 DNF 安装 Niri 和依赖，第二条以当前用户身份应用配置。

```sh
git clone https://github.com/BadShun/niri_config.git
cd niri_config
./install-deps.sh
./apply-config.sh
```

如果软件已经装好，直接运行 `./apply-config.sh`。以 Fedora 44 的软件包为准，使用 Niri 26.04 或兼容版本和支持 Wayland 的 Rofi 2.x。其他发行版可以按其软件包名称安装 [同样的依赖](install-deps.sh)，再运行配置脚本。

应用后在登录界面的会话菜单选择 **Niri**。已有桌面会话也可以从终端运行 `niri` 来预览窗口模式。

### 保留已有的软件设置

用 `--skip-config` 跳过指定软件的配置，可以重复传入。下面的命令会保留已有的输入法和终端设置。

```sh
./apply-config.sh --skip-config fcitx5 --skip-config alacritty
```

可用名称为 `alacritty`、`fcitx5`、`hyprlock`、`mako`、`rofi`、`waybar` 和 `xwaylandvideobridge`。跳过 Waybar 或 Rofi 时，Niri 会通过该软件的默认路径读取你的配置。跳过 Fcitx5 时，Niri 仍会自动启动输入法，并使用你已有的输入法设置。

## 配置内容

- Niri 窗口四角圆角、Chrome 半宽打开、终端毛玻璃，以及窗口模式与独立会话使用不同修饰键的快捷键面板。VMware 客户机额外应用软件光标设置。
- Waybar 显示工作区、窗口标题、时间、日期、托盘、网络、亮度、音量和锁屏/电源按钮。点击时间可查看实时秒钟，点击日期可打开月历、翻月和返回今天。再次点击对应按钮或点击桌面其他位置即可收起，弹窗不会占用键盘焦点。
- Hyprlock 使用毛玻璃密码输入框，与 Waybar 锁屏按钮及 `Super+Alt+L` 快捷键联动；锁屏模糊背景默认为「暮色山峦」，并在通过 `Super+Shift+W` 切换壁纸时自动按显示器同步（静态壁纸用原图，视频壁纸由 `ffmpeg` 提取并缓存高清帧）。
- Rofi 打开时按名称显示应用，输入即可筛选，浏览到列表首尾时会停住。
- 屏幕右上角完整显示最多三条通知，更多通知以错开的卡片边缘叠在第三条后面。鼠标移到堆叠卡片时展开全部通知，移出通知区域后收起。Mako 处理通知动作、超时和历史，紧急通知使用淡粉色边框。
- Cliphist 记录文字和图片。按 `Super+V` 打开与启动器同款毛玻璃主题的历史菜单，图片条目带缩略图预览（由 ImageMagick 生成并缓存）。选中一项按回车会复制并自动粘贴到当前输入框（wtype 模拟按键，终端自动改用 Ctrl+Shift+V）。
- 按 `Super+Shift+W` 打开毛玻璃主题的壁纸切换菜单，支持全部显示器同步设置或按单个显示器独立设置。自动发现 Steam Wallpaper Engine 创意工坊视频壁纸（通过 `mpvpaper` 循环播放，默认静音并开启硬解）以及本地静态壁纸（回退 `swaybg`），带缩略图预览与静音/暂停控制，重启后自动恢复各屏配置。在 Fedora 上播放 4K H.264/HEVC 视频壁纸时，建议通过 RPM Fusion 安装完整版 `ffmpeg` 及对应核显/显卡 VA-API 驱动（如 Intel 的 `intel-media-driver`）以启用硬件解码。
- Alacritty 使用 JetBrains Mono、半透明背景和内边距。仓库内含普通及斜体可变字体，安装到当前用户的字体目录。
- Fcitx5 在 Niri 中自动启动或连接现有实例，使用 `Ctrl+Space` 切换中文输入。仓库附带 [OriDark 候选框主题](https://github.com/Reverier-Xu/Ori-fcitx5)和[雾凇拼音](https://github.com/iDvel/rime-ice)，完整方案需要 librime 的 Lua 插件。已有 Rime 配置的机器应用后，可从托盘菜单执行「重新部署」，再在 Rime 激活时按 `F4` 选择「雾凇拼音」。
- XWayland Video Bridge 的用户自启动项已禁用。

| 操作 | KDE 窗口模式 | 独立 Niri 会话 |
| --- | --- | --- |
| 打开终端 | `Alt+T` | `Super+T` |
| 搜索应用 | `Alt+D` | `Super+D` |
| 查看快捷键 | `Alt+Shift+/` | `Super+Shift+/` |

配置默认写入 `~/.config` 和 `~/.local/share`，并支持 XDG 自定义目录。应用脚本会将需要替换的文件备份到 `~/.local/state/niri-config/backups`。备份按 `config` 和 `data` 分别对应配置与数据目录。脚本涵盖桌面配置，Chrome 账户数据和 Rime 用户词库需由各自的工具迁移。

`config/niri/config.kdl` 派生自 [Niri 的默认配置](https://github.com/niri-wm/niri/blob/49fc6117/resources/default-config.kdl)，Niri 的授权见 [LICENSE](LICENSE)。[JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) 字体的授权随字体目录一起提供。 [SIL Open Font License](assets/fonts/JetBrainsMono/OFL.txt)
