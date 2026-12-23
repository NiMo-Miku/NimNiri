"""软件包详情字段名称汉化。"""

from __future__ import annotations

import re

from .env import pad_display

FIELD_LABELS = {
    "Repository": "软件来源", "Name": "软件名称", "Version": "软件版本",
    "Description": "软件说明", "Architecture": "适用架构", "URL": "项目主页",
    "Licenses": "许可协议", "Groups": "软件分组", "Provides": "提供功能",
    "Depends On": "依赖软件", "Optional Deps": "可选依赖", "Required By": "被谁依赖",
    "Optional For": "可选用于", "Conflicts With": "冲突软件", "Replaces": "替代软件",
    "Download Size": "下载大小", "Installed Size": "安装大小", "Compressed Size": "压缩大小",
    "Packager": "打包人员", "Build Date": "构建日期", "Install Date": "安装日期",
    "Install Reason": "安装原因", "Install Script": "安装脚本", "Validated By": "校验方式",
    "Backup Files": "备份文件", "Installed From": "安装来源", "Package Base": "基础包名",
    "Maintainer": "维护人员", "First Submitted": "首次提交", "Last Modified": "最近更新",
    "Votes": "投票数量", "NumVotes": "投票数量", "Popularity": "受欢迎度",
    "Out-of-date": "过期标记", "Out Of Date": "过期标记", "Keywords": "关键词",
    "AUR URL": "AUR 主页", "AUR Page": "AUR 主页", "Make Deps": "构建依赖",
    "Check Deps": "测试依赖", "MakeDepends": "构建依赖", "CheckDepends": "测试依赖",
    "Depends": "依赖软件", "OptDepends": "可选依赖", "License": "许可协议",
    "Conflicts": "冲突软件", "PackageBase": "基础包名", "URLPath": "源码路径",
    "ID": "包编号", "PackageBaseID": "基础包编号", "Submitter": "提交人员",
    "FirstSubmitted": "首次提交", "LastModified": "最近更新", "OutOfDate": "过期标记",
}

def localize_info(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^([^ :][^:]*?)\s*:\s*(.*)$", line)
        if match and match[1].strip() in FIELD_LABELS:
            label = FIELD_LABELS[match[1].strip()]
            lines.append(f"{pad_display(label, 8)}  {match[2]}")
        elif line[:1].isspace():
            lines.append(" " * 10 + line.lstrip())
        else:
            lines.append(line)
    return "\n".join(lines)
