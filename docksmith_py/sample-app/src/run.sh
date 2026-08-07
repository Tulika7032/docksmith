#!/bin/sh
echo "=== ${APP_NAME} v${APP_VERSION} ==="
echo "${GREETING}, World! Running inside a Docksmith container."
echo "Working directory: $(pwd)"
echo "Filesystem root: isolated from host"
echo ""
echo "Files in /app:"
ls /app
echo ""
echo "Container exiting cleanly."
