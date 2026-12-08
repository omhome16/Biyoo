FROM mcr.microsoft.com/playwright/python:v1.64.1-noble

ENV DISPLAY=:99 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl git jq nodejs npm ripgrep \
        novnc openbox supervisor websockify x11-utils x11vnc xvfb \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o pwuser -g pwuser /workspace/bots /workspace/shared \
        /workspace/artifacts /workspace/skills /data/chrome-profile \
    && chown pwuser:pwuser /workspace

WORKDIR /opt/sandbox
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m virtualenv /opt/biyoo-venv \
    && /opt/biyoo-venv/bin/python -m pip install -r requirements.txt

RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends pcmanfm wmctrl xterm \
    && rm -rf /var/lib/apt/lists/*

RUN apt-get -o Acquire::Retries=3 update -qq \
    && apt-get -o Acquire::Retries=3 install -y -qq --no-install-recommends \
        adwaita-icon-theme desktop-file-utils feh file fonts-dejavu-core mousepad x11-xserver-utils xdg-utils \
    && test -f /usr/share/applications/org.xfce.mousepad.desktop \
    && update-desktop-database /usr/share/applications \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=pwuser:pwuser desktop/mimeapps.list /home/pwuser/.config/mimeapps.list
COPY --chown=pwuser:pwuser desktop/gtk-settings.ini /home/pwuser/.config/gtk-3.0/settings.ini
COPY desktop/desktop-session.sh desktop/ridge-at-dusk.jpg desktop/terminal.Xresources ./desktop/
COPY desktop/openbox.themerc /usr/share/themes/Biyoo-Dusk/openbox-3/themerc
RUN sed '/<theme>/,/<\/theme>/ { s|<name>Clearlooks</name>|<name>Biyoo-Dusk</name>|; s|<name>sans</name>|<name>DejaVu Sans</name>|; s|<size>8</size>|<size>10</size>|; }' \
        /etc/xdg/openbox/rc.xml > /opt/sandbox/desktop/openbox.xml
COPY daemon/ ./daemon/
COPY supervisord.conf ./

USER pwuser
EXPOSE 8080 6080
CMD ["/usr/bin/supervisord", "-c", "/opt/sandbox/supervisord.conf"]
