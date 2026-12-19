"""The desktop window: the page shown in its own native window (WebView2,
through pywebview) instead of a browser tab. Windows only."""
import ctypes
import os

TITLE = "Buzzer Studio"
ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")

_window = None


def available():
    try:
        import webview  # noqa: F401
        return True
    except Exception:
        return False


def _find():
    return ctypes.windll.user32.FindWindowW(None, TITLE)


def _set_icon():
    """Give the window and its taskbar button the app's icon"""
    hwnd = _find()
    if not hwnd or not os.path.isfile(ICON):
        return
    user32 = ctypes.windll.user32
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_void_p]
    for which, size in ((0, 16), (1, 32)):          # ICON_SMALL, ICON_BIG
        icon = user32.LoadImageW(None, ICON, 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        if icon:
            user32.SendMessageW(hwnd, 0x80, which, icon)            # WM_SETICON


def focus_existing():
    """Bring the window of an already running copy to the front.
    Returns False if there is none."""
    hwnd = _find()
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def run(url):
    """Show the window and block until it is closed. Must be called on the
    main thread."""
    global _window
    import webview
    # Without this the taskbar groups the window under Python's icon
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BuzzerStudio.App")
    except Exception:
        pass
    _window = webview.create_window(TITLE, url, width=1180, height=840,
                                    min_size=(720, 560), background_color="#0d0f12",
                                    text_select=True)
    _window.events.shown += _set_icon
    webview.start()
    _window = None


def close():
    """Close the window from another thread; run() then returns"""
    window = _window
    if window is not None:
        try:
            window.destroy()
        except Exception:
            pass
