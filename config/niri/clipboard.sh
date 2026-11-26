#!/bin/sh
set -eu

# Niri sessions may start without the user's bin directory on PATH.
export PATH="$PATH:$HOME/.local/bin"

case "$1" in
    watch)
        exec wl-paste --watch cliphist store
        ;;
    menu)
        tab=$(printf '\t')
        # 与启动器同款毛玻璃主题；跳过 rofi 配置时回退到默认主题。
        theme="${XDG_CONFIG_HOME:-$HOME/.config}/rofi/niri-glass.rasi"
        if [ -f "$theme" ]; then
            set -- -no-config -theme "$theme" -theme-str '
                entry { placeholder: "剪贴板历史"; }
                window { width: 700px; }
                inputbar { children: [entry]; }
                mainbox { spacing: 10px; }
                element { spacing: 0; }
                element-icon { size: 96px; vertical-align: 0.5; }
                element-text { vertical-align: 0.5; margin: 0 0 0 -96px; }
                listview { lines: 6; require-input: false; cycle: false; }'
        else
            set -- -theme-str '
                element { spacing: 0; }
                element-icon { size: 96px; vertical-align: 0.5; }
                element-text { vertical-align: 0.5; margin: 0 0 0 -96px; }
                listview { lines: 6; cycle: false; }'
        fi
        if ! entries=$(cliphist list) || [ -z "$entries" ]; then
            exec rofi "$@" -e '没有可用的剪贴板历史。复制内容后再试。'
        fi
        cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/cliphist-thumbs"
        mkdir -p "$cache_dir"
        rows=$(mktemp)
        ids=$(mktemp)
        trap 'rm -f -- "$rows" "$ids"' EXIT

        # 为图片条目生成缩略图缓存，作为 rofi 条目图标显示预览。
        printf '%s\n' "$entries" | cut -f1 > "$ids"
        printf '%s\n' "$entries" | while IFS="$tab" read -r id preview; do
            icon=
            case "$preview" in
                *'binary data'*)
                    case "$preview" in
                        *png*|*jpeg*|*jpg*|*gif*|*bmp*|*webp*|*tiff*|*x-icon*|*svg*)
                            thumb="$cache_dir/$id.png"
                            if [ ! -s "$thumb" ] && command -v magick >/dev/null 2>&1; then
                                if ! printf '%s\t%s' "$id" "$preview" | cliphist decode |
                                    magick -[0] -thumbnail 192x192 png:"$thumb" 2>/dev/null; then
                                    rm -f -- "$thumb"
                                fi
                            fi
                            if [ -s "$thumb" ]; then
                                icon=$thumb
                            fi
                            ;;
                    esac
                    ;;
            esac
            if [ -n "$icon" ]; then
                # 图片条目只显示缩略图，不带文字。
                printf '%s\t\000icon\037%s\n' "$id" "$icon"
            else
                printf '%s\t%s\n' "$id" "$preview"
            fi
        done > "$rows"

        # 清理已不在历史中的缩略图。
        for thumb in "$cache_dir"/*.png; do
            [ -f "$thumb" ] || continue
            printf '%s\n' "${thumb##*/}"
        done | sed 's/\.png$//' | grep -vxF -f "$ids" | while IFS= read -r stale; do
            rm -f -- "$cache_dir/$stale.png"
        done

        if selection=$(rofi "$@" -dmenu -i -no-custom -p '剪贴板' -show-icons \
            -display-column-separator "$tab" -display-columns 2 < "$rows") &&
            [ -n "$selection" ]; then
            printf '%s\n' "$selection" | cliphist decode | wl-copy
            # rofi 退出后焦点回到原窗口，模拟粘贴按键直接贴入输入框。
            if command -v wtype >/dev/null 2>&1; then
                sleep 0.2
                app=$(niri msg focused-window 2>/dev/null |
                    sed -n 's/.*App ID: "\(.*\)"/\1/p' | tr 'A-Z' 'a-z')
                case "$app" in
                    *alacritty*|*kitty*|*foot*|*wezterm*|*konsole*|*gnome-terminal*|*xfce4-terminal*|*xterm*)
                        wtype -M ctrl -M shift -P v -p v -m shift -m ctrl
                        ;;
                    *)
                        wtype -M ctrl -P v -p v -m ctrl
                        ;;
                esac
            fi
        fi
        ;;
esac