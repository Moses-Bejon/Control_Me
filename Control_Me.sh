#!/usr/bin/env bash

# Resolve the directory of this script (handles symlinks)
SOURCE="${BASH_SOURCE[0]}"
while [ -h "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ "$SOURCE" != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"

# Allow overriding project dir; default to the script's directory
PROJECT_DIR="${SCRLLM_PROJECT_DIR:-$SCRIPT_DIR}"

# Move to project directory so relative paths behave consistently
cd "$PROJECT_DIR" || {
  echo "Failed to cd to project directory: $PROJECT_DIR"
  exit 1
}

# Configuration (overridable via env)

# lock file
LOCKFILE="${SCRLLM_LOCKFILE:-/tmp/control_me.lock}"

# Virtual environment directory (defaults to project-local .venv/)
# Trailing slash preserved to keep relative semantics if overridden
DEFAULT_VENV="${PROJECT_DIR}/.venv/"
VENVPATH="${VENVPATH:-$DEFAULT_VENV}"

# Main and requirements paths (relative to the project dir by default)
MAIN="${SCRLLM_MAIN:-$PROJECT_DIR/main.py}"
REQUIREMENTS="${SCRLLM_REQUIREMENTS:-$PROJECT_DIR/requirements.txt}"
LOGFILE="${SCRLLM_LOGFILE:-$PROJECT_DIR/output.log}"

check_running() {
    # $1: pattern to search for
    if hash pgrep &>/dev/null; then
        pgrep -f "$1" &>/dev/null
    elif [[ "$OSTYPE" == cygwin* || "$OSTYPE" == msys* ]]; then
        # Git Bash/Cygwin fallback
        find /proc -maxdepth 1 -type d -regextype sed -regex '^.\+/[0-9]\+' \
          -exec bash -c 'xargs -0 < {}/cmdline' \; | grep -F "$1" &>/dev/null
    else
        ps -ef | grep -F "$1" | grep -v grep &>/dev/null
    fi
}

pause_script() {
    if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
        echo "An error occurred. Pausing the script. Press [Enter] to continue..."
        [ -f "$LOCKFILE" ] && rm -f "$LOCKFILE"
        read
    fi
    exit 1
}

detect_python() {
    if command -v python3 >/dev/null 2>&1; then
        echo "python3"
    elif command -v python >/dev/null 2>&1; then
        echo "python"
    elif command -v py >/dev/null 2>&1; then
        # Windows Python launcher
        echo "py -3"
    else
        return 1
    fi
}

is_gnome_wayland() {
    local session_type="${XDG_SESSION_TYPE,,}"
    local desktop="${XDG_CURRENT_DESKTOP:-} ${DESKTOP_SESSION:-} ${GNOME_DESKTOP_SESSION_ID:-}"
    desktop="${desktop,,}"

    if [[ "$session_type" != "wayland" ]]; then
        [[ -z "$session_type" && -n "$WAYLAND_DISPLAY" ]] || return 1
    fi
    [[ "$desktop" == *gnome* ]]
}

setup_gnome_wayland_capture() {
    is_gnome_wayland || return 0

    local -a packages install_command missing_packages
    local package manager
    if command -v apt-get >/dev/null 2>&1 && command -v dpkg-query >/dev/null 2>&1; then
        manager="apt"
        packages=(
            python3-gi
            gir1.2-gstreamer-1.0
            gir1.2-gst-plugins-base-1.0
            gstreamer1.0-pipewire
            gstreamer1.0-plugins-base
        )
    elif command -v dnf >/dev/null 2>&1 && command -v rpm >/dev/null 2>&1; then
        manager="dnf"
        packages=(
            python3-gobject
            gstreamer1
            gstreamer1-plugins-base
            gstreamer1-plugin-pipewire
        )
    elif command -v pacman >/dev/null 2>&1; then
        manager="pacman"
        packages=(
            python-gobject
            gstreamer
            gst-plugins-base
            gst-plugin-pipewire
        )
    else
        echo "GNOME Wayland detected, but no supported package manager was found."
        echo "Install the Python GObject bindings, GStreamer introspection/base plugins, and PipeWire GStreamer plugin for your distribution."
        return 0
    fi

    missing_packages=()
    for package in "${packages[@]}"; do
        case "$manager" in
            apt)
                dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null | grep -qx installed \
                    || missing_packages+=("$package")
                ;;
            dnf)
                rpm -q "$package" >/dev/null 2>&1 || missing_packages+=("$package")
                ;;
            pacman)
                pacman -Q "$package" >/dev/null 2>&1 || missing_packages+=("$package")
                ;;
        esac
    done

    if ((${#missing_packages[@]} == 0)); then
        return 0
    fi

    echo "GNOME Wayland detected. Installing flash-free screenshot dependencies: ${missing_packages[*]}"
    case "$manager" in
        apt) install_command=(apt-get install -y "${missing_packages[@]}") ;;
        dnf) install_command=(dnf install -y "${missing_packages[@]}") ;;
        pacman) install_command=(pacman -S --needed --noconfirm "${missing_packages[@]}") ;;
    esac

    if [[ "$EUID" -eq 0 ]]; then
        "${install_command[@]}" || {
            echo "Could not install flash-free screenshot dependencies; Control Me will continue."
            return 0
        }
    elif [[ -t 0 ]] && command -v sudo >/dev/null 2>&1; then
        sudo "${install_command[@]}" || {
            echo "Could not install flash-free screenshot dependencies; Control Me will continue."
            return 0
        }
    elif command -v pkexec >/dev/null 2>&1; then
        pkexec "${install_command[@]}" || {
            echo "Could not install flash-free screenshot dependencies; Control Me will continue."
            return 0
        }
    elif command -v sudo >/dev/null 2>&1; then
        sudo -n "${install_command[@]}" || {
            echo "Administrator permission is needed to install flash-free screenshot dependencies."
            echo "Run the launcher from a terminal or install the dependencies with your package manager."
            return 0
        }
    else
        echo "Administrator permission is needed to install flash-free screenshot dependencies."
        echo "Install these packages with your distribution's package manager: ${missing_packages[*]}"
    fi
}

# Prepare env file
if [[ -n "$SCRLLM_ENV_FILE" && ! -e "$SCRLLM_ENV_FILE" ]]; then
    [ ! -e "${SCRLLM_ENV_FILE%/*}" ] && mkdir -p "${SCRLLM_ENV_FILE%/*}"
    touch "$SCRLLM_ENV_FILE"
fi

# -------------------------------
# Locking (skip when run from systemd)
# -------------------------------
if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
    if [ -e "$LOCKFILE" ]; then
        echo "Another instance is already running. Exiting."
        pause_script
    else
        touch "$LOCKFILE" || { echo "Failed to create lockfile: $LOCKFILE"; pause_script; }
        # Ensure lock removal on exit
        trap 'status=$?; [ -f "$LOCKFILE" ] && rm -f "$LOCKFILE"; exit $status' EXIT
    fi
fi

# Install the optional flash-free capture dependencies only on GNOME Wayland.
setup_gnome_wayland_capture

# Ensure venv exists
PY_CMD="$(detect_python)" || { echo "Python not found on PATH."; pause_script; }

if [ ! -d "${VENVPATH%/}" ]; then
    echo "Virtual environment not found at ${VENVPATH}. Creating one..."
    mkdir -p "${VENVPATH%/}" || { echo "Failed to create venv directory: ${VENVPATH}"; pause_script; }
    # shellcheck disable=SC2086
    $PY_CMD -m venv "${VENVPATH%/}" || { echo "Failed to create virtual environment."; pause_script; }
fi

# Activate venv
if [[ "$OSTYPE" == cygwin* || "$OSTYPE" == msys* ]]; then
    [ -z "$SCREENSHOT_DIRECTORY" ] && SCREENSHOT_DIRECTORY="${HOME}/Pictures/Screenshots"
    ACTIVATE="${VENVPATH%/}/Scripts/activate"
else
    ACTIVATE="${VENVPATH%/}/bin/activate"
fi

# shellcheck disable=SC1090
source "$ACTIVATE" || { echo "Failed to activate virtual environment at $ACTIVATE"; pause_script; }

# Install requirements (if present)
if [ -f "$REQUIREMENTS" ]; then
    if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
        python -m pip install -r "$REQUIREMENTS" >/dev/null 2>&1
    else
        python -m pip install -r "$REQUIREMENTS"
    fi
    if [ $? -ne 0 ]; then
        echo "Failed to install required Python packages from $REQUIREMENTS."
        pause_script
    fi
fi

# Prevent duplicate runs (when not systemd)
if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
    RUN_PATTERN="$MAIN --control_me"
    if check_running "$RUN_PATTERN"; then
        echo "Python script is already running. Exiting."
        rm -f "$LOCKFILE"
        exit 1
    fi
fi

# Launch
if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
    nohup python -u "$MAIN" --control_me > "$LOGFILE" 2>&1 &
    rc=$?
else
    python -u "$MAIN" --control_me
    rc=$?
fi

# Post-launch check (non-systemd)
if [ -z "$SCRLLM_SYSTEMD_UNIT" ]; then
    if [ $rc -eq 0 ]; then
        echo "Python script started successfully. Check '$LOGFILE' for output."
    else
        echo "Failed to start the Python script."
        pause_script
    fi
fi