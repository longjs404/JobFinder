#pragma once
#include <windows.h>
#include <shellapi.h>
#include <commctrl.h>
#include <cwchar>
#include "resource.h"

namespace suite {
class Tray {
 public:
  Tray(HWND hwnd, HINSTANCE instance, const wchar_t* title) {
    data_.cbSize = static_cast<DWORD>(sizeof(data_));
    data_.hWnd = hwnd;
    data_.uID = 1;
    data_.uFlags = NIF_ICON | NIF_TIP | NIF_MESSAGE;
    data_.uCallbackMessage = kTray;
    data_.hIcon = LoadIconW(instance, MAKEINTRESOURCEW(IDI_APP_ICON));
    wcscpy_s(data_.szTip, title);
    if (data_.hIcon && SetWindowSubclass(hwnd, Proc, 1, reinterpret_cast<DWORD_PTR>(this))) {
      attached_ = true;
      Add();
    }
  }
  ~Tray() { Detach(); }
  Tray(const Tray&) = delete;
  Tray& operator=(const Tray&) = delete;

 private:
  static constexpr UINT kTray = WM_APP + 347;
  NOTIFYICONDATAW data_{};
  bool attached_ = false;
  bool active_ = false;
  bool quitting_ = false;
  const UINT recreated_ = RegisterWindowMessageW(L"TaskbarCreated");

  void Add() { active_ = Shell_NotifyIconW(NIM_ADD, &data_) != FALSE; }
  void Detach() {
    if (active_) Shell_NotifyIconW(NIM_DELETE, &data_);
    if (attached_) RemoveWindowSubclass(data_.hWnd, Proc, 1);
    active_ = attached_ = false;
  }
  void Show() {
    ShowWindow(data_.hWnd, SW_RESTORE);
    SetForegroundWindow(data_.hWnd);
  }
  void Menu() {
    const auto menu = CreatePopupMenu();
    if (!menu) { Show(); return; }
    AppendMenuW(menu, MF_STRING, 1, L"\u6253\u5f00");
    AppendMenuW(menu, MF_STRING, 2, L"\u9000\u51fa");
    POINT pt{};
    GetCursorPos(&pt);
    SetForegroundWindow(data_.hWnd);
    const auto id = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON |
        TPM_NONOTIFY, pt.x, pt.y, 0, data_.hWnd, nullptr);
    DestroyMenu(menu);
    PostMessageW(data_.hWnd, WM_NULL, 0, 0);
    if (id == 1) Show();
    if (id == 2) {
      quitting_ = true;
      PostMessageW(data_.hWnd, WM_CLOSE, 0, 0);
    }
  }
  static LRESULT CALLBACK Proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp,
                               UINT_PTR, DWORD_PTR ref) {
    auto* self = reinterpret_cast<Tray*>(ref);
    if (msg == WM_NCDESTROY) self->Detach();
    if (self->recreated_ && msg == self->recreated_) {
      self->Add();
      if (!self->active_ && !IsWindowVisible(hwnd)) self->Show();
    }
    if (msg == kTray && wp == self->data_.uID) {
      if (lp == WM_LBUTTONUP) self->Show();
      if (lp == WM_RBUTTONUP) self->Menu();
      return 0;
    }
    if (msg == WM_CLOSE && !self->quitting_) {
      if (!self->active_) self->Add();
      if (self->active_) {
        ShowWindow(hwnd, SW_HIDE);
        return 0;
      }
    }
    return DefSubclassProc(hwnd, msg, wp, lp);
  }
};
}  // namespace suite
