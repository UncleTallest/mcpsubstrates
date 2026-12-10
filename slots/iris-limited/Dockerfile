FROM mcpsubstrates-drive-file-pilot:20261209-1
COPY google_oauth.py limited_drive.py /app/mcpsubstrates/app/
COPY picker_app.py dashboard.html iris-drive-picker.js shell-theme.css site.css /opt/iris-limited/
RUN python3 -m py_compile /app/mcpsubstrates/app/google_oauth.py /app/mcpsubstrates/app/limited_drive.py /opt/iris-limited/picker_app.py
