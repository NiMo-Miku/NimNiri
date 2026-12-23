# NimNiri 工具包内容

工具包支持在 TUI 中按分类逐项选择，也可以使用 --items 指定内容。

## 默认内容

| 分类 | 内容 | 软件包 | 说明 |
| --- | --- | --- | --- |
| 开发工具 | Git 版本控制 | git | 分布式版本控制与仓库操作 |
| 终端与 Shell | Fish Shell | fish | 交互式 Shell 与项目 Fish 配置 |
| 终端与 Shell | Kitty 终端 | kitty | GPU 加速终端模拟器与当前配置 |
| 系统 TUI | btop 资源监视器 | btop | 查看 CPU、内存、磁盘和网络资源 |
| 文件管理 | Yazi 文件管理器 | yazi | 终端文件管理器，支持预览和批量操作 |

## 系统与终端

| 分类 | 内容 | 软件包 | 说明 |
| --- | --- | --- | --- |
| 系统 TUI | Fastfetch 系统信息 | fastfetch | 终端展示系统、桌面和硬件摘要 |
| 终端与 Shell | fzf 模糊查找 | fzf | 通用交互式模糊筛选器 |
| 开发工具 | ripgrep 文本检索 | ripgrep | 快速递归搜索代码和文本 |
| 文件管理 | fd 文件检索 | fd | 快速文件查找工具 |
| 系统 TUI | ncdu 磁盘分析 | ncdu | 终端交互式磁盘空间分析器 |
| 开发工具 TUI | Lazygit Git TUI | lazygit | Git 仓库的终端交互界面 |

## 文本查看与编辑

| 分类 | 内容 | 软件包 | 说明 |
| --- | --- | --- | --- |
| 文本工具 | bat 文本查看器 | bat | 带语法高亮和分页的文本查看器 |
| 文本工具 | Less 文本查看器 | less | 日志和长文本分页查看器 |
| 文本编辑器 | Neovim 文本编辑器 | neovim | 可扩展的终端文本编辑器 |
| 文本编辑器 | Helix 文本编辑器 | helix | 带语法高亮和多选编辑的终端编辑器 |
| 文本编辑器 | Mousepad 图形编辑器 | mousepad | 轻量级 GTK 文本编辑器 |
| 文档工具 | Zathura 文档查看器 | zathura, zathura-pdf-mupdf | 键盘驱动的 PDF 和文档查看器 |

## 视频与图片

| 分类 | 内容 | 软件包 | 说明 |
| --- | --- | --- | --- |
| 视频工具 | mpv 视频播放器 | mpv | 支持广泛格式和硬件加速的视频播放器 |
| 视频工具 | VLC 视频播放器 | vlc, vlc-plugins-all | 支持本地与网络媒体的通用播放器 |
| 视频工具 | Celluloid 视频播放器 | celluloid | 基于 GTK 的 mpv 图形界面 |
| 图片工具 | imv 图片查看器 | imv | Wayland/X11 下的轻量图片查看器 |
| 图片工具 | swayimg 图片查看器 | swayimg | 适合平铺桌面的 Wayland 图片查看器 |
| 图片工具 | Gwenview 图片管理 | gwenview | 图片查看、旋转、裁剪与基础管理 |

## 音乐与桌面

| 分类 | 内容 | 软件包 | 说明 |
| --- | --- | --- | --- |
| 音乐工具 | cmus 音乐播放器 | cmus | 轻量级终端音乐播放器 |
| 音乐工具 | Amberol 音乐播放器 | amberol | 简洁的本地音乐播放器 |
| 音乐工具 TUI | ncmpcpp 音乐 TUI | ncmpcpp, mpd | MPD 的终端客户端 |
| 桌面工具 | Wayland 剪贴板 | wl-clipboard | wl-copy 与 wl-paste 剪贴板命令 |

## 选择示例

    nimniri tools list
    nimniri tools install tools --items mpv,imv,neovim
    nimniri tools remove tools
