"""Bounded foreground Moments batch. Preview by default; explicit --apply.
No background interaction, network APIs, account switching or bypass of client checks.
Skip unclear labels only after verified menu dismissal; stop on unsafe window state.
Counts click requests, not server-confirmed likes.
"""
import argparse
import ctypes
from pathlib import Path
import time
import shutil
import subprocess
import re

import cv2
import numpy as np
from PIL import Image, ImageGrab


class Stop(Exception):
    pass


def load(path):
    with Image.open(path) as im:
        a = np.array(im.convert('L'))
    if min(a.shape) < 5 or a.std() < 1:
        raise Stop(f'Invalid template: {path}')
    return a


def matches(frame, template, threshold=0.90):
    h, w = template.shape
    if frame.shape[0] < h or frame.shape[1] < w:
        return []
    scores = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
    out = []
    for _ in range(20):
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if not np.isfinite(score) or score < threshold:
            break
        out.append((x + w//2, y + h//2, float(score)))
        scores[max(0,y-h//2):y+h//2+1, max(0,x-w//2):x+w//2+1] = -1
    return out



def like_candidates(frame, template, menu):
    x,y,_ = menu
    h,w = template.shape
    l,r = max(0,x-max(450,5*w)), max(0,x-12)
    t,b = max(0,y-max(50,h)), min(frame.shape[0],y+max(50,h))
    return [(a+l,c+t,s) for a,c,s in matches(frame[t:b,l:r], template)]


def find_like(frame, template, menu):
    found = like_candidates(frame, template, menu)
    if len(found) != 1:
        raise Stop(f'Like template matches: {len(found)}. No Like click.')
    return found[0]


def appearance(before, after, template, target):
    x,y,_ = target
    h,w = template.shape
    y0,x0 = y-h//2,x-w//2
    old = before[y0:y0+h,x0:x0+w]
    new = after[y0:y0+h,x0:x0+w]
    if old.shape != template.shape or new.shape != template.shape:
        return False, -1.0, -1.0, 0.0
    old_score = float(cv2.matchTemplate(old, template, cv2.TM_CCOEFF_NORMED)[0,0])
    new_score = float(cv2.matchTemplate(new, template, cv2.TM_CCOEFF_NORMED)[0,0])
    diff = float(np.mean(cv2.absdiff(old,new)))
    valid = (np.isfinite(old_score) and np.isfinite(new_score)
             and old_score <= 0.80 and new_score >= 0.90
             and new_score - old_score >= 0.10 and diff >= 5.0)
    return valid, old_score, new_score, diff


def popup_is_expected(gui, process, expected, hit_root, point):
    """Accept only a visible, bounded Qt popup of the selected application."""
    main, bounds = expected
    if not hit_root or not gui.IsWindowVisible(hit_root):
        return False, 'popup not visible'
    cls = gui.GetClassName(hit_root)
    if cls != 'Qt51514QWindowToolSaveBits':
        return False, f'unexpected popup class={cls}'
    main_tid, main_pid = process.GetWindowThreadProcessId(main)
    popup_tid, popup_pid = process.GetWindowThreadProcessId(hit_root)
    if not main_pid or popup_pid != main_pid:
        return False, f'process mismatch main={main_pid} popup={popup_pid}'
    owner = gui.GetWindow(hit_root, 4)  # GW_OWNER
    root_owner = gui.GetAncestor(hit_root, 3)  # GA_ROOTOWNER
    if root_owner == main or owner == main:
        relation = 'owned popup'
    elif not owner and root_owner == hit_root and main_tid and main_tid == popup_tid:
        # Qt may create an unowned native popup on the same UI thread.
        relation = 'unowned same-UI-thread popup'
    else:
        return False, f'unrelated owner={owner} root_owner={root_owner}'
    l,t,r,b = bounds
    pl,pt,pr,pb = gui.GetWindowRect(hit_root)
    x,y = point
    if not (l <= pl < pr <= r and t <= pt < pb <= b and pl <= x < pr and pt <= y < pb):
        return False, f'popup outside expected client bounds: {(pl,pt,pr,pb)}'
    if pr-pl > 550 or pb-pt > 180:
        return False, f'popup too large: {pr-pl}x{pb-pt}'
    return True, f'{relation}; pid={popup_pid}; tid={popup_tid}; owner={owner}; root_owner={root_owner}'




def menu_bottom_margin(template):
    # Leave room for the popup (up to 180 pixels high) around the menu.
    # Do not loosen the popup ownership or client-bounds checks.
    return max(100, template.shape[0] // 2 + 8)


def visible_menus(frame, template, after_y=-1):
    h, w = frame.shape
    margin = menu_bottom_margin(template)
    return sorted((m for m in matches(frame, template)
                   if m[0] >= w * .70 and m[1] >= h * .12
                   and m[1] > after_y and m[1] < h - margin),
                  key=lambda m: (m[1], -m[2]))


def next_stable_menu(snapshot, template, after_y, wait, timeout=2.5):
    end = time.monotonic() + timeout
    previous, count, empty = None, 0, 0
    while time.monotonic() < end:
        frame = snapshot()
        candidates = visible_menus(frame, template, after_y)
        target = candidates[0] if candidates else None
        if target is None:
            empty += 1
            previous, count = None, 0
            if empty >= 3:
                return frame, None
        else:
            empty = 0
            count = count + 1 if (previous is not None and
                      all(abs(target[i]-previous[i]) <= 2 for i in (0,1))) else 1
            previous = target
            if count >= 3:
                return frame, target
        wait(.12)
    raise Stop('Menu did not stabilize. No click sent.')


def exact_label(text):
    text = re.sub(r'[\s\W_]+', '', text)
    if text in ('取消', '取消赞', '取消讚'):
        return 'LIKED'
    if text in ('赞', '讚'):
        return 'UNLIKED'
    return 'UNKNOWN'


def read_label(crop, exe):
    if crop.size == 0:
        return 'UNKNOWN'
    roi = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    flag = cv2.THRESH_BINARY_INV if np.median(roi) < 128 else cv2.THRESH_BINARY
    _, roi = cv2.threshold(roi, 0, 255, flag | cv2.THRESH_OTSU)
    roi = cv2.copyMakeBorder(roi, 20,20,20,20,cv2.BORDER_CONSTANT,value=255)
    ok, enc = cv2.imencode('.png', roi)
    if not ok:
        return 'UNKNOWN'
    try:
        out = subprocess.run([exe, 'stdin', 'stdout', '-l', 'chi_sim', '--psm', '7'],
                             input=enc.tobytes(), capture_output=True, timeout=3,
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return 'UNKNOWN'
    if out.returncode != 0:
        return 'UNKNOWN'
    raw = out.stdout.decode('utf-8', errors='replace').strip()
    label = exact_label(raw)
    print(f'[OCR] {label}', flush=True)
    return label


def crop_at(frame, target, template):
    x,y = target[:2]
    h,w = template.shape
    return frame[y-h//2:y-h//2+h, x-w//2:x-w//2+w]


def is_fresh_unliked(before, after, template, target):
    crop = crop_at(after,target,template)
    return (crop.shape == template.shape and target[2] >= .95
            and appearance(before,after,template,target)[0]
            and float(np.mean(cv2.absdiff(crop,template))) <= 15.0)


def feed_change(a,b):
    if a.shape != b.shape:
        return float('inf')
    h,w = a.shape
    return float(np.mean(cv2.absdiff(a[h//5:h-8,w//5:w-8],
                                     b[h//5:h-8,w//5:w-8])))


def measure_scroll_shift(old, new):
    """Estimate upward translation of overlapping feed content, in pixels.

    Return None when overlap is ambiguous. Fixed chrome / repeated flat areas
    are not evidence of a scroll. Each vote uses a textured, unique patch.
    """
    if old.shape != new.shape or old.ndim != 2:
        return None
    h, w = old.shape
    ph = min(64, max(32, h // 18))
    pw = min(144, max(56, w // 9))
    top = int(h * .14)
    votes = []
    for fy in (.32, .44, .56, .68, .80, .89):
        y = int(h * fy)
        if y + ph >= h - 8:
            continue
        for fx in (.27, .43, .60, .72):
            x = int(w * fx)
            if x + pw >= w - 8:
                continue
            patch = old[y:y+ph, x:x+pw]
            if patch.std() < 14:
                continue
            area = new[top:min(h, y+ph+4), x:x+pw]
            if area.shape[0] < ph:
                continue
            scores = cv2.matchTemplate(area, patch, cv2.TM_CCOEFF_NORMED).ravel()
            k = int(np.argmax(scores))
            best = float(scores[k])
            if not np.isfinite(best) or best < .94:
                continue
            other = scores.copy()
            other[max(0,k-5):k+6] = -1
            if best - float(other.max()) < .035:
                continue
            offset = y - (top + k)
            if offset < 8:
                continue
            aligned = new[top+k:top+k+ph, x:x+pw]
            if float(np.mean(cv2.absdiff(patch, aligned))) > 12:
                continue
            votes.append((offset, y, x))
    if len(votes) < 3:
        return None
    best = max(( [v for v in votes if abs(v[0]-seed[0])<=3]
                 for seed in votes), key=len)
    if (len(best)<3 or len(best)*3 < len(votes)*2 or
            len({v[1] for v in best}) < 2 or len({v[2] for v in best}) < 2):
        return None
    return int(round(float(np.median([v[0] for v in best]))))


def advance_frontier(after_y, shift):
    if not isinstance(shift, int) or shift <= 0:
        raise ValueError('Scroll displacement is not verified')
    return max(-1, after_y - shift)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--apply', action='store_true', help='Send a bounded batch of Like clicks')
    ap.add_argument('--title', default='微信')
    ap.add_argument('--delay', type=int, choices=range(3,31), default=5, metavar='3..30')
    ap.add_argument('--limit', type=int, choices=range(1,1001), default=3, metavar='1..1000')
    ap.add_argument('--scrolls', type=int, choices=range(0,1001), default=2, metavar='0..1000', help='Bounded navigation budget; does not increase Like click limit')
    ap.add_argument('--scroll-clicks', type=int, choices=range(1,301), default=24, metavar='1..300', help='Mouse wheel notches per scroll (not pixels; default 24)')
    ap.add_argument('--scroll-gap-ms', type=int, choices=range(25,101), default=40, metavar='25..100', help='Delay between wheel groups in milliseconds')
    ap.add_argument('--session-seconds', type=int, choices=range(180,1801), default=600, metavar='180..1800', help='Session time budget in seconds, excluding startup delay (default 600)')
    args = ap.parse_args()
    sent = skipped = unclear = scrolls = inspected = 0
    try:
        if not hasattr(ctypes,'windll'):
            raise Stop('Windows only')
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        import win32gui
        import win32api
        import win32process
        import pyautogui as pg
        pg.FAILSAFE = True
        pg.PAUSE = .10
        here = Path(__file__).resolve().parent
        menu_t = load(here/'moments_menu_current.png')
        like_t = load(here/'moments_like_current.png')
        unlike_path = here/'moments_unlike_current.png'
        unlike_t = load(unlike_path) if unlike_path.is_file() else None
        ocr = r'D:\Tools\tesseract.exe'
        if not Path(ocr).is_file():
            ocr = shutil.which('tesseract')
        if args.apply and not ocr:
            raise Stop('Tesseract not found. No clicks sent.')
        deadline = time.monotonic() + args.delay + args.session_seconds

        def check_cancel():
            pg.failSafeCheck()
            if win32api.GetAsyncKeyState(0x1B) & 0x8000:
                raise Stop('ESC cancelled')
            if time.monotonic() > deadline:
                raise Stop('Session time limit reached')

        def wait(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                check_cancel()
                time.sleep(min(.04,max(0,end-time.monotonic())))

        def info():
            check_cancel()
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd or win32gui.GetWindowText(hwnd) != args.title or win32gui.IsIconic(hwnd):
                raise Stop('Foreground must be the selected WeChat window')
            if win32gui.GetClassName(hwnd) != 'Qt51514QWindowIcon':
                raise Stop('Unexpected window class')
            cl,ct,cr,cb = win32gui.GetClientRect(hwnd)
            l,t = win32gui.ClientToScreen(hwnd,(cl,ct))
            r,b = win32gui.ClientToScreen(hwnd,(cr,cb))
            sw,sh = pg.size()
            if not (0 <= l < r <= sw and 0 <= t < b <= sh):
                raise Stop('Keep full window on primary display')
            return hwnd,(l,t,r,b)

        def snap():
            if info() != expected:
                raise Stop('Window changed')
            a = np.array(ImageGrab.grab(bbox=expected[1]).convert('L'))
            l,t,r,b = expected[1]
            if a.shape != (b-t,r-l) or info() != expected:
                raise Stop('Capture size or window changed')
            return a

        def target_hit(point, allow_popup=False):
            if info() != expected:
                raise Stop('Window changed before action')
            l,t,r,b = expected[1]
            x,y = l+int(point[0]), t+int(point[1])
            if not (l <= x < r and t <= y < b):
                raise Stop('Point outside window')
            hit = win32gui.WindowFromPoint((x,y))
            root = win32gui.GetAncestor(hit,2) if hit else 0
            if not hit or root != expected[0]:
                if not allow_popup or not hit or not root:
                    raise Stop('Target covered by another window')
                accepted, detail = popup_is_expected(win32gui,win32process,expected,root,(x,y))
                if not accepted:
                    raise Stop('Popup ownership validation failed: '+detail)
            if info() != expected or win32gui.WindowFromPoint((x,y)) != hit:
                raise Stop('Window or hit changed before action')
            return x,y,hit

        def click(point, allow_popup=False):
            x,y,hit = target_hit(point,allow_popup)
            pg.moveTo(x,y)
            check_cancel()
            x2,y2,hit2 = target_hit(point,allow_popup)
            if (x,y,hit)!=(x2,y2,hit2):
                raise Stop('Target changed after pointer movement')
            pg.click(x,y)

        def popup_for(menu=None):
            if info()!=expected:
                raise Stop('Window changed during popup check')
            l,t,r,b=expected[1]
            found=[]
            def enum(hwnd,_):
                if not win32gui.IsWindowVisible(hwnd) or win32gui.GetClassName(hwnd)!='Qt51514QWindowToolSaveBits':
                    return True
                pl,pt,pr,pb=win32gui.GetWindowRect(hwnd)
                if menu is not None:
                    x,y=l+menu[0],t+menu[1]
                    if not (pr <= x+12 and x-pr <= 90 and pt-8 <= y <= pb+8):
                        return True
                center=((pl+pr)//2,(pt+pb)//2)
                valid,_=popup_is_expected(win32gui,win32process,expected,hwnd,center)
                if valid:
                    found.append((hwnd,(pl-l,pt-t,pr-l,pb-t)))
                return True
            win32gui.EnumWindows(enum,None)
            if len(found)>1:
                raise Stop('Multiple owned popups; state unclear')
            return found[0] if found else None

        def raw_qt_popups():
            # Diagnostic inventory: do not use these handles to authorize clicks.
            if info() != expected:
                raise Stop('Window changed during popup inventory')
            _, main_pid = win32process.GetWindowThreadProcessId(expected[0])
            found = []
            def enum(hwnd, _):
                if hwnd == expected[0] or not win32gui.IsWindowVisible(hwnd):
                    return True
                cls = win32gui.GetClassName(hwnd)
                if not cls.startswith('Qt'):
                    return True
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid == main_pid and cls != 'Qt51514QWindowIcon':
                    rect = win32gui.GetWindowRect(hwnd)
                    center = ((rect[0]+rect[2])//2, (rect[1]+rect[3])//2)
                    ok, reason = popup_is_expected(win32gui,win32process,expected,hwnd,center)
                    found.append((hwnd, cls, rect, ok, reason))
                return True
            win32gui.EnumWindows(enum, None)
            return found

        def wait_popup(menu, before):
            end=time.monotonic()+2.5
            prev=None
            seen=False
            while time.monotonic()<end:
                frame=snap()
                popup=popup_for(menu)
                if popup and popup==prev:
                    return frame,popup
                seen = seen or popup is not None
                prev=popup
                wait(.12)
            # A non-opening candidate is different from an unknown open popup.
            # Only skip if repeated observations show the original view and no popup.
            print(f'[POPUP TIMEOUT] menu={menu[:2]} frame={before.shape[1]}x{before.shape[0]}', flush=True)
            if seen:
                raise Stop('Popup appeared but did not stabilize; inspect manually')
            for _ in range(3):
                frame=snap()
                raw=raw_qt_popups()
                if raw:
                    for row in raw:
                        print(f'[POPUP DIAG] {row}', flush=True)
                    raise Stop('Unverified Qt window present; no further action')
                if popup_for() is not None:
                    raise Stop('Unverified menu present; no further action')
                # Compare the entire frame and the area around the clicked control.
                x,y=menu[:2]
                h,w=frame.shape
                t,b=max(0,y-100),min(h,y+100)
                l,r=max(0,x-550),min(w,x+60)
                local=float(np.mean(cv2.absdiff(before[t:b,l:r],frame[t:b,l:r])))
                whole=float(np.mean(cv2.absdiff(before,frame)))
                print(f'[POPUP DIAG] no Qt popup; local_change={local:.2f}; frame_change={whole:.2f}', flush=True)
                if local>1.0 or whole>1.0 or like_candidates(frame,like_t,menu):
                    raise Stop('View changed after menu click; inspect manually')
                wait(.12)
            print('[SKIP] Menu did not open; unchanged view confirmed', flush=True)
            return frame,None

        def close_check():
            end=time.monotonic()+1.5
            while time.monotonic()<end:
                if popup_for() is None:
                    return
                wait(.10)
            raise Stop('Popup did not close; no further action')

        def liked_text(frame,popup):
            _,(l,t,r,b)=popup
            w=r-l
            # Read only the left menu label; multiple crops for varying icon/label spacing.
            for frac in (.20,.14,.27,.10):
                check_cancel()
                if read_label(frame[t:b,l+int(w*frac):l+int(w*.49)],ocr)=='LIKED':
                    return True
            return False

        def dismiss(menu, popup, reason):
            # Escape closes only a verified, currently owned popup. Never toggle a
            # menu button to dismiss it: that can reopen a menu which just closed.
            active = popup_for()
            if active is None:
                print(f'[DISMISS] Already closed: {reason}', flush=True)
                return
            if active != popup or popup_for(menu) != popup:
                raise Stop('Popup changed before dismissal')
            check_cancel()
            if info() != expected or popup_for() != popup:
                raise Stop('Window or popup changed before dismissal')
            pg.press('esc')
            # GetAsyncKeyState observes synthetic keys too; pg.press releases it
            # before the following cancellation check. A held user ESC still stops.
            close_check()
            print(f'[DISMISS] {reason}', flush=True)

        def handle(before, menu):
            if popup_for() is not None or like_candidates(before,like_t,menu):
                raise Stop('Close any open menu before continuing')
            current=snap()
            cand=[m for m in visible_menus(current,menu_t)
                  if all(abs(m[i]-menu[i])<=2 for i in (0,1))]
            if len(cand)!=1:
                raise Stop('Menu moved before click')
            menu=cand[0]
            click(menu)
            frame,popup=wait_popup(menu,current)
            if popup is None:
                return 'NO_POPUP'
            found=like_candidates(frame,like_t,menu)
            if len(found)==1 and is_fresh_unliked(current,frame,like_t,found[0]):
                target=found[0]
                crop=crop_at(frame,target,like_t)
                # Independent OCR on the actual Like label, not on the reference file.
                label=read_label(crop[:,int(crop.shape[1]*.50):],ocr)
                if label != 'UNLIKED':
                    known_liked = label == 'LIKED' or liked_text(frame, popup)
                    dismiss(menu, popup, 'Already liked' if known_liked else 'Unclear label; no Like click')
                    return 'SKIPPED' if known_liked else 'UNCLEAR'
                check_cancel()
                latest_frame=snap()
                latest=like_candidates(latest_frame,like_t,menu)
                if (popup_for(menu)!=popup or len(latest)!=1 or
                    latest[0][:2]!=target[:2] or not is_fresh_unliked(current,latest_frame,like_t,latest[0])):
                    raise Stop('Like button changed; no click')
                click(latest[0],allow_popup=True)
                # Count the click request, then verify menu closure in main.
                return 'SENT'
            # A cancellation label is never clicked. Only known already-liked menus can be skipped.
            liked=False
            if unlike_t is not None:
                _,(l,t,r,b)=popup
                left=frame[t:b,l:l+(r-l)//2]
                liked=any(m[2]>=.95 for m in matches(left,unlike_t,.95))
            if not liked:
                liked=liked_text(frame,popup)
            if liked:
                dismiss(menu, popup, 'Already liked')
                return 'SKIPPED'
            dismiss(menu, popup, f'Unknown label; candidates={len(found)}; no Like click')
            return 'UNCLEAR'

        def scroll_page():
            if popup_for() is not None or raw_qt_popups():
                raise Stop('Menu or unverified Qt window still open; will not scroll')
            old=snap()
            h,w=old.shape
            # Aim at the body of the feed, not the right-hand menu column.
            point=(int(w*.60),int(h*.60))
            x,y,hit=target_hit(point)
            pg.moveTo(x,y)
            if target_hit(point)!=(x,y,hit):
                raise Stop('Scroll target changed')
            check_cancel()
            print(f'[WHEEL] Down {args.scroll_clicks} notches at {(x,y)}', flush=True)
            # Send bounded wheel groups, checking the foreground between groups.
            # Larger distances may leave insufficient overlap for shift validation.
            remaining = args.scroll_clicks
            started = time.monotonic()
            old_pause = pg.PAUSE
            try:
                # Avoid paying PyAutoGUI's global pause in addition to the
                # explicit wheel-group delay. Keep all per-group checks.
                pg.PAUSE = 0.0
                while remaining:
                    if popup_for() is not None or raw_qt_popups():
                        raise Stop('Unexpected popup during scroll')
                    if target_hit(point)!=(x,y,hit):
                        raise Stop('Scroll target changed')
                    check_cancel()
                    step=min(6,remaining)
                    pg.scroll(-step)
                    remaining-=step
                    if remaining:
                        wait(args.scroll_gap_ms / 1000.0)
            finally:
                pg.PAUSE = old_pause
            print(f'[TIMING] wheel_input={time.monotonic()-started:.3f}s',flush=True)
            settle_started = time.monotonic()
            wait(.25)
            end=time.monotonic()+3.5
            prev=None
            moved=False
            stable=0
            peak=0.0
            while time.monotonic()<end:
                fresh=snap()
                change=feed_change(old,fresh)
                peak=max(peak,change)
                moved=moved or change>1.5
                if moved and prev is not None and feed_change(prev,fresh)<.8 and change>1.5:
                    stable+=1
                    if stable>=2:
                        shift=measure_scroll_shift(old,fresh)
                        print(f'[WHEEL RESULT] changed={change:.2f}; stable=True; shift_px={shift}',flush=True)
                        print(f'[TIMING] settle_and_track={time.monotonic()-settle_started:.3f}s; viewport_height={h}px',flush=True)
                        return shift
                else:
                    stable=0
                prev=fresh
                wait(.16)
            print(f'[WHEEL RESULT] peak_change={peak:.2f}; stable=False',flush=True)
            print(f'[TIMING] settle_timeout={time.monotonic()-settle_started:.3f}s; viewport_height={h}px',flush=True)
            return None

        print(f'Open Moments and close menus. Starting in {args.delay}s. ESC cancels.',flush=True)
        wait(args.delay)
        expected=info()
        if popup_for() is not None:
            raise Stop('Close any open menu before starting')
        if not args.apply:
            frame=snap()
            print('Preview:',[(m[:2],round(m[2],3)) for m in visible_menus(frame,menu_t)],flush=True)
            print('No clicks or scrolls sent.')
            return 0
        after_y=-1
        while sent<args.limit and inspected<40:
            before,menu=next_stable_menu(snap,menu_t,after_y,wait)
            if menu is None:
                print(f'[NEXT] No further safe visible candidate (bottom margin={menu_bottom_margin(menu_t)}px); scrolls={scrolls}/{args.scrolls}',flush=True)
                if scrolls>=args.scrolls:
                    break
                shift=scroll_page()
                if shift is None:
                    raise Stop('Scroll displacement not verified; will not re-open old candidates')
                scrolls+=1
                old_frontier=after_y
                after_y=advance_frontier(after_y,shift)
                print(f'[CURSOR] {old_frontier} -> {after_y} (upward shift={shift}px)',flush=True)
                print(f'[SCROLL] {scrolls}/{args.scrolls}',flush=True)
                continue
            inspected+=1
            print(f'[POST] {inspected} menu={menu[:2]} score={menu[2]:.3f}',flush=True)
            post_started=time.monotonic()
            result=handle(before,menu)
            print(f'[TIMING] inspect_and_handle={time.monotonic()-post_started:.3f}s',flush=True)
            if result=='SENT':
                sent+=1
                print(f'[SENT] {sent}/{args.limit} Like click requests (not independently verified)',flush=True)
                close_check()
            elif result == 'SKIPPED':
                skipped+=1
                print(f'[SKIP] Already liked: {skipped}',flush=True)
            elif result in ('UNCLEAR', 'NO_POPUP'):
                unclear+=1
                print(f'[SKIP] {result}; no Like click: {unclear}',flush=True)
            else:
                raise Stop('Unexpected task result')
            after_y=menu[1]+max(16,menu_t.shape[0]//2)
            print(f'[NEXT] Search below y={after_y}',flush=True)
            wait(.30)
        print(f'[END REASON] {"click limit" if sent>=args.limit else "inspection limit" if inspected>=40 else "navigation limit"}',flush=True)
        print('Batch finished. Leave Moments open to preserve the current view where possible. Check actual state manually.',flush=True)
        return 0
    except (Stop,OSError,ImportError,KeyboardInterrupt) as exc:
        print(f'[STOP] {exc}',flush=True)
        return 1
    except Exception as exc:
        print(f'[STOP] {type(exc).__name__}: {exc}',flush=True)
        return 1
    finally:
        print(f'[SUMMARY] clicks_sent={sent}, already_liked_skipped={skipped}, unclear_skipped={unclear}, scrolls={scrolls}, inspected={inspected}',flush=True)


if __name__ == '__main__':
    raise SystemExit(main())
