"""Media key event filter and listener thread (Windows). Requires PySide6 and ctypes on Windows."""
import sys
import struct
import logging
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QThread, Signal, QTimer

logger = logging.getLogger(__name__)

_HAS_CTYPES = False
if sys.platform == 'win32':
    try:
        import ctypes
        from ctypes import wintypes
        _HAS_CTYPES = True
    except ImportError:
        pass

class MediaKeyEventFilter(QAbstractNativeEventFilter):
    """Native event filter to intercept WM_APPCOMMAND for next/previous media keys
    Also handles custom Windows messages from AutoHotkey for keyboard shortcuts"""
    
    def __init__(self):
        super().__init__()
        self.media_next_callback = None
        self.media_prev_callback = None
        # Custom Windows messages for AutoHotkey communication (WM_USER + offset)
        # These allow AutoHotkey to trigger actions without window focus
        self.WM_USER = 0x0400
        self.WM_BANDCAMP_NEXT = self.WM_USER + 1
        self.WM_BANDCAMP_PREV = self.WM_USER + 2
        self.WM_BANDCAMP_PLAY_PAUSE = self.WM_USER + 3
    
    def setCallbacks(self, next_callback, prev_callback):
        """Set callbacks for media key events"""
        self.media_next_callback = next_callback
        self.media_prev_callback = prev_callback
    
    def nativeEventFilter(self, eventType, message):
        """Filter native events to catch WM_APPCOMMAND"""
        # Only process Windows messages
        if sys.platform != 'win32' or not _HAS_CTYPES or eventType != b'windows_generic_MSG':
            return False, 0
        
        try:
            import ctypes
            from ctypes import wintypes
            
            # Windows constants
            WM_APPCOMMAND = 0x0319
            APPCOMMAND_MEDIA_NEXT = 11
            APPCOMMAND_MEDIA_PREV = 12
            APPCOMMAND_MEDIA_PLAY_PAUSE = 14
            
            # In PySide6, message is a pointer to MSG structure
            # We need to cast it carefully - message might be an integer pointer or a ctypes pointer
            try:
                # Try to interpret message as a pointer
                if isinstance(message, int):
                    # It's a pointer address
                    msg_ptr = ctypes.cast(message, ctypes.POINTER(wintypes.MSG))
                else:
                    # It might already be a pointer-like object
                    msg_ptr = ctypes.cast(ctypes.c_void_p(message), ctypes.POINTER(wintypes.MSG))
                
                msg = msg_ptr.contents
            except (ValueError, TypeError, AttributeError, ctypes.ArgumentError):
                # If we can't cast, just pass through (not a message we can handle)
                return False, 0
            
            # Process WM_APPCOMMAND messages (media keys) and WM_COPYDATA (AutoHotkey IPC)
            WM_APPCOMMAND = 0x0319
            WM_COPYDATA = 0x004A
            
            # Handle WM_COPYDATA messages from AutoHotkey (works without focus)
            if msg.message == WM_COPYDATA:
                try:
                    # WM_COPYDATA structure: lParam points to COPYDATASTRUCT
                    # COPYDATASTRUCT: dwData (ULONG_PTR), cbData (DWORD), lpData (PVOID)
                    # ULONG_PTR size depends on architecture (4 bytes on 32-bit, 8 bytes on 64-bit)
                    import struct
                    is_64bit = struct.calcsize("P") == 8
                    
                    if is_64bit:
                        # 64-bit: dwData (8 bytes), cbData (4 bytes), lpData (8 bytes) = 20 bytes
                        class COPYDATASTRUCT(ctypes.Structure):
                            _fields_ = [("dwData", ctypes.c_ulonglong),  # ULONG_PTR on 64-bit
                                       ("cbData", ctypes.c_ulong),        # DWORD
                                       ("lpData", ctypes.c_void_p)]       # PVOID
                    else:
                        # 32-bit: dwData (4 bytes), cbData (4 bytes), lpData (4 bytes) = 12 bytes
                        class COPYDATASTRUCT(ctypes.Structure):
                            _fields_ = [("dwData", ctypes.c_ulong),      # ULONG_PTR on 32-bit
                                       ("cbData", ctypes.c_ulong),        # DWORD
                                       ("lpData", ctypes.c_void_p)]       # PVOID
                    
                    copy_data = ctypes.cast(msg.lParam, ctypes.POINTER(COPYDATASTRUCT)).contents
                    command_id = copy_data.dwData
                    
                    # Command IDs: 1=Next, 2=Prev, 3=PlayPause
                    if command_id == 1:  # Next track
                        logger.info("WM_COPYDATA: Next track from AutoHotkey")
                        if self.media_next_callback:
                            QTimer.singleShot(0, self.media_next_callback)
                            return True, 0  # Handled
                    elif command_id == 2:  # Previous track
                        logger.info("WM_COPYDATA: Previous track from AutoHotkey")
                        if self.media_prev_callback:
                            QTimer.singleShot(0, self.media_prev_callback)
                            return True, 0  # Handled
                    elif command_id == 3:  # Play/Pause
                        logger.debug("WM_COPYDATA: Play/Pause from AutoHotkey")
                        # Could add callback here if needed
                        return False, 0  # Let Qt handle it for now
                except Exception as e:
                    logger.warning(f"Error processing WM_COPYDATA: {e}")
                    import traceback
                    logger.debug(traceback.format_exc())
                    return False, 0
            
            # Only process WM_APPCOMMAND messages
            if msg.message != WM_APPCOMMAND:
                return False, 0
            
            # Extract command from lParam (high word)
            cmd = (msg.lParam >> 16) & 0x7FFF
            logger.info(f"Media key event filter: Received WM_APPCOMMAND, command={cmd} (hwnd={msg.hwnd})")
            
            if cmd == APPCOMMAND_MEDIA_NEXT:
                logger.info("Media key: Next track detected (nativeEventFilter)")
                if self.media_next_callback:
                    # Use QTimer to call in main thread safely
                    QTimer.singleShot(0, self.media_next_callback)
                    return True, 0  # Handled
                else:
                    logger.warning("Media key: Next callback not set!")
            elif cmd == APPCOMMAND_MEDIA_PREV:
                logger.info("Media key: Previous track detected (nativeEventFilter)")
                if self.media_prev_callback:
                    # Use QTimer to call in main thread safely
                    QTimer.singleShot(0, self.media_prev_callback)
                    return True, 0  # Handled
                else:
                    logger.warning("Media key: Previous callback not set!")
            elif cmd == APPCOMMAND_MEDIA_PLAY_PAUSE:
                # Let Qt handle play/pause (don't intercept)
                logger.debug(f"Media key: Play/Pause detected (letting Qt handle it)")
            
        except Exception as e:
            # Only log unexpected errors (not casting errors which are normal)
            if "cast" not in str(e).lower() and "argument" not in str(e).lower():
                logger.warning(f"Error in nativeEventFilter: {e}")
        
        # Let Qt handle everything else (including play/pause)
        return False, 0

# ============================================================================
# MEDIA KEY LISTENER THREAD (fallback - kept for compatibility)
# ============================================================================


class MediaKeyListenerThread(QThread):
    """Thread to listen for media keys using a Windows message-only window (safer than nativeEvent)"""
    media_next = Signal()
    media_prev = Signal()
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = True
        self.hwnd = None
    
    def run(self):
        """Run the media key listener using a Windows message-only window"""
        if sys.platform != 'win32' or not _HAS_CTYPES:
            logger.info("Media key listener: Not on Windows or ctypes unavailable, skipping")
            return
        
        try:
            import ctypes
            from ctypes import wintypes
            
            # Windows constants
            WM_APPCOMMAND = 0x0319
            APPCOMMAND_MEDIA_NEXT = 11
            APPCOMMAND_MEDIA_PREV = 12
            HWND_MESSAGE = -3  # Message-only window
            
            # Windows API functions
            user32 = ctypes.windll.user32
            
            # Window class name
            class_name = "BandcampPlayerMediaKeyWindow"
            
            # Define WNDPROC callback
            WNDPROC = ctypes.WINFUNCTYPE(
                wintypes.LPARAM,  # Return type
                wintypes.HWND,    # hwnd
                wintypes.UINT,    # uMsg
                wintypes.WPARAM,  # wParam
                wintypes.LPARAM   # lParam
            )
            
            def window_proc(hwnd, uMsg, wParam, lParam):
                """Window procedure to handle WM_APPCOMMAND"""
                if uMsg == WM_APPCOMMAND:
                    # Extract command from lParam (high word)
                    cmd = (lParam >> 16) & 0x7FFF
                    
                    if cmd == APPCOMMAND_MEDIA_NEXT:
                        logger.info("Media key: Next track detected (message window)")
                        self.media_next.emit()
                        return 1  # Handled
                    elif cmd == APPCOMMAND_MEDIA_PREV:
                        logger.info("Media key: Previous track detected (message window)")
                        self.media_prev.emit()
                        return 1  # Handled
                
                # Default window procedure
                return user32.DefWindowProcW(hwnd, uMsg, wParam, lParam)
            
            # Create window procedure
            wnd_proc = WNDPROC(window_proc)
            
            # Register window class
            wc = wintypes.WNDCLASSW()
            wc.lpfnWndProc = wnd_proc
            wc.lpszClassName = class_name
            wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
            
            atom = user32.RegisterClassW(ctypes.byref(wc))
            if not atom:
                logger.warning("Failed to register window class for media keys")
                return
            
            # Create message-only window
            self.hwnd = user32.CreateWindowExW(
                0,  # dwExStyle
                class_name,
                None,  # Window name
                0,  # dwStyle
                0, 0, 0, 0,  # x, y, width, height
                HWND_MESSAGE,  # hWndParent (message-only)
                None,  # hMenu
                wc.hInstance,
                None  # lpParam
            )
            
            if not self.hwnd:
                logger.warning("Failed to create message-only window for media keys")
                user32.UnregisterClassW(class_name, wc.hInstance)
                return
            
            logger.info("Message-only window created for media key detection")
            
            # Message loop
            msg = wintypes.MSG()
            bRet = wintypes.BOOL()
            while self.running:
                bRet = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if bRet == 0:  # WM_QUIT
                    break
                elif bRet == -1:  # Error
                    logger.warning("GetMessage error in media key window")
                    break
                else:
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
            
            # Cleanup
            if self.hwnd:
                user32.DestroyWindow(self.hwnd)
                self.hwnd = None
            user32.UnregisterClassW(class_name, wc.hInstance)
            
        except Exception as e:
            logger.warning(f"Media key listener error: {e}")
            import traceback
            logger.warning(traceback.format_exc())
    
    def stop(self):
        """Stop the listener thread"""
        self.running = False
        # Post a quit message to break the message loop
        if sys.platform == 'win32' and self.hwnd:
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.windll.user32
                user32.PostQuitMessage(0)
            except Exception:
                pass
        self.quit()
        self.wait()

# ============================================================================
# QT-BASED PLAYER WIDGETS (Regular/Mini/Micro Modes)
# ============================================================================

