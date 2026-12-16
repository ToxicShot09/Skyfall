"""What is under a point, from Windows' UI Automation."""

from __future__ import annotations

import os
from ctypes import wintypes

import comtypes
import comtypes.client

from skyfall_desktop.platform.base import Target

# Control type ids, and what to call them. The names are the ones the engine's safety check knows.
_ACTS = {50000: "button", 50031: "button", 50002: "checkbox", 50005: "link", 50011: "menu item", 50013: "tab or option", 50019: "tab or option", 50007: "list item"}
_TEXT = {50003: "text field", 50004: "text field"}
_OTHER = {50020: "text", 50006: "image", 50030: "document"}
_STOP_AT = {50030, 50032}  # document, window: nothing above these is the control that was meant


class UIAutomation:
    """Belongs to the thread that creates it."""

    def __init__(self):
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError as e:
            # RPC_E_CHANGED_MODE: this thread already uses COM in the other mode (the main thread
            # does, once comtypes is imported). It is initialised, which is all that is needed.
            if e.winerror != -2147417850:
                raise
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as api

        self._uia = comtypes.CoCreateInstance(api.CUIAutomation8._reg_clsid_, interface=api.IUIAutomation2, clsctx=comtypes.CLSCTX_INPROC_SERVER)
        # An app that has stopped responding must not hold up the task.
        self._uia.ConnectionTimeout = 500
        self._uia.TransactionTimeout = 500
        self._walker = self._uia.ControlViewWalker

    def target_at(self, px: int, py: int, width: int, height: int) -> Target | None:
        try:
            hit = self._uia.ElementFromPoint(wintypes.POINT(px, py))
            if not hit or hit.CurrentProcessId == os.getpid():
                return None
            # The hit is often a label or icon inside the real control: look a few levels up for it.
            chosen, kind = hit, hit.CurrentControlType
            element = hit
            for _ in range(3):
                if kind in _ACTS or kind in _TEXT or element.CurrentControlType in _STOP_AT:
                    break
                element = self._walker.GetParentElement(element)
                if not element:
                    break
                if element.CurrentControlType in _ACTS:
                    chosen, kind = element, element.CurrentControlType
            secure = bool(chosen.CurrentIsPassword)
            role = "password field" if secure else _ACTS.get(kind) or _TEXT.get(kind) or _OTHER.get(kind) or "area"
            rect = None
            if kind in _ACTS or kind in _TEXT:  # a generic container would outline half the window
                r = chosen.CurrentBoundingRectangle
                if r.right - r.left > 2 and r.bottom - r.top > 2:
                    rect = (r.left / width, r.top / height, (r.right - r.left) / width, (r.bottom - r.top) / height)
            return Target(role, " ".join((chosen.CurrentName or "").split())[:80], rect)
        except (comtypes.COMError, OSError, ValueError):
            return None
