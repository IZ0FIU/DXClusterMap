#!/bin/sh
# Launcher for the RPM installation of DX Cluster Map.
export QT_LOGGING_RULES="${QT_LOGGING_RULES:-qt.qpa.wayland.textinput=false}"
exec /usr/bin/python3 -s /usr/share/dxcluster-map/main.py "$@"
