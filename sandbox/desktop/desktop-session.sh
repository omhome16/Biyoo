#!/bin/sh
set -eu

desktop=/opt/sandbox/desktop
attempts=0
until xdpyinfo >/dev/null 2>&1; do
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 60 ]; then
        echo 'The X display did not become ready.' >&2
        exit 1
    fi
    sleep 0.1
done

xrdb -merge "$desktop/terminal.Xresources" || echo 'Could not load the terminal colors.' >&2
feh --no-fehbg --bg-fill "$desktop/ridge-at-dusk.jpg" || echo 'Could not load the desktop wallpaper.' >&2
exec /usr/bin/openbox --sm-disable --config-file "$desktop/openbox.xml"
