# -*- coding: utf-8 -*-
"""
中国大学MOOC 网页版自动助手（demo 版）
========================================
用 Playwright 驱动你电脑上已装的 Edge/Chrome 浏览器，操作 www.icourse163.org 网页版：

  - 课中弹题自动作答（默认开启；答错会从反馈页学习正确答案，第二次做对）
  - 课件讨论区自动回复「超神自动做讨论」（默认关闭，按 d 开启）
  - 课件文档自动浏览「超神自动看文档」（默认关闭，按 n 开启）

控制台命令（运行时输入回车确认）：
  k       开启/关闭视频弹题自动作答（默认关闭）
  b       开启/关闭倍速学习（需先按 k 开启视频弹题，x10 倍速 + 伪造学习时长）
  d / t   开启/关闭「超神自动做讨论」（开启期间视频弹题识别自动暂停）
  n       开启/关闭「超神自动看文档」
  s       立即扫描当前页讨论区
  x       导出页面结构（排错用）
  q       退出

首次运行：run.bat 会自动 pip 安装 playwright；使用系统 Edge，无需下载浏览器内核。
登录一次后会自动记住（浏览器数据存在 browser_profile 目录）。
"""

import base64
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    print("缺少 playwright，请双击 run.bat 运行（会自动安装），或手动：")
    print("  python -m pip install playwright -i https://pypi.tuna.tsinghua.edu.cn/simple")
    sys.exit(1)

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
BANK_PATH = BASE / "quiz_bank.json"
DONE_PATH = BASE / "discuss_done.json"
DOC_DONE_PATH = BASE / "document_done.json"
LOG_PATH = BASE / "run_log.txt"
LOCK_PATH = BASE / "run.lock"

DEFAULT_CONFIG = {
    "api_key": "",
    "base_url": "https://api.deepseek.com",
    "model": "deepseek-chat",
    "browser": "msedge",
    "user_data_dir": "browser_profile",
    "quiz_auto": False,
    "discuss_enabled": False,
    "discuss_skip_existing": True,
    "speed": 10,
    "poll_interval_sec": 0.5,
}


def acquire_instance_lock():
    """防止同时开两个实例（会争抢浏览器配置导致启动失败）。"""
    try:
        if LOCK_PATH.exists():
            try:
                pid = int((LOCK_PATH.read_text(encoding="utf-8") or "").strip() or 0)
            except Exception:
                pid = 0
            if pid and pid != os.getpid():
                try:
                    os.kill(pid, 0)   # 进程还在
                    log("检测到已经有一个实例在运行（PID {}）。请先关闭那个窗口再运行。".format(pid), "ERROR")
                    return False
                except OSError:
                    pass   # 进程已退出，陈旧锁，覆盖
        LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except Exception:
        return True


def release_instance_lock():
    try:
        LOCK_PATH.unlink()
    except Exception:
        pass


def decode_return_url(u):
    """从 changeCookie.htm?returnUrl=base64 里解出真正的目标地址。"""
    try:
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(u).query)
        ru = q.get("returnUrl", [None])[0]
        if not ru:
            return None
        ru = ru.replace("-", "+").replace("_", "/")
        pad = "=" * (-len(ru) % 4)
        return base64.b64decode(ru + pad).decode("utf-8", "ignore")
    except Exception:
        return None


def clean_session_files():
    """清掉浏览器的“会话恢复”数据，避免每次启动恢复旧标签页拖慢加载（不动 Cookie/登录）。"""
    prof = BASE / CFG["user_data_dir"] / "Default"
    for name in ("Sessions", "Sessions_Encrypted", "EdgeSessions"):
        d = prof / name
        if d.exists():
            try:
                shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass


def log(msg, level="INFO"):
    line = "[{}][{}] {}".format(datetime.now().strftime("%H:%M:%S"), level, msg)
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, encoding="utf-8-sig") as f:
                user = json.load(f)
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception as e:
            log("config.json 解析失败：{}".format(e), "WARN")
    return cfg


CFG = load_config()


def llm(prompt, max_tokens=600):
    cfg = CFG
    url = (cfg["base_url"] or "https://api.deepseek.com").rstrip("/") + "/chat/completions"
    payload = json.dumps({
        "model": cfg["model"] or "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + (cfg["api_key"] or "").strip(),
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data["choices"][0]["message"]["content"] or "").strip()


def norm(s):
    return re.sub(r"[\s，。！？、,.!?；;：:（）()\"'“”‘’\-—_~·]+", "", s or "").lower()


def load_json(path, default):
    if path.exists():
        try:
            with open(path, encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ------------------------------------------------------------------ JS 片段（弹题）

DETECT_QUIZ_JS = r"""
() => {
  function opts(el){
    const out=[], seen=new Set();
    (function walk(n){
      for(const c of n.children||[]){
        const t=(c.innerText||'').trim();
        if(!t) continue;
        const m=t.match(/^([A-Da-d])\s*[.、．:：)]\s*([\s\S]*)$/);
        if(m){
          const hasMore = /\n\s*[A-Da-d]\s*[.、．:：)]/.test(t);
          if(!hasMore){
            const text=m[2].replace(/\s+/g,' ').trim();
            if(text){
              const key=m[1].toUpperCase()+'|'+text.slice(0,20);
              if(!seen.has(key)){ seen.add(key); out.push({letter:m[1].toUpperCase(), text}); }
              continue;
            }
          }
        }
        walk(c);
      }
    })(el);
    return out;
  }
  let best=null;
  for(const el of document.querySelectorAll('div,section,form,li,ul,dl,article')){
    const t=el.innerText||'';
    if(t.length<12||t.length>3000) continue;
    if(!/(提交|确定)/.test(t)) continue;
    const o=opts(el);
    if(o.length<2) continue;
    if(!best||t.length<best.len) best={len:t.length, el, o};
  }
  if(!best) return null;
  let q=best.el.innerText||'';
  for(const x of best.o) if(x.text) q=q.split(x.text).join('');
  q=q.replace(/提交|确定|单选题|多选题|判断题|填空题/g,'');
  q=q.replace(/(^|[\s\n])[A-Da-d]\s*[.、．:：)]\s*/g,' ');
  q=q.replace(/\s+/g,' ').trim();
  return {question:q.slice(0,400), is_fill:false, options:best.o.map(x=>({letter:x.letter,text:x.text}))};
}
"""

DETECT_FILL_JS = r"""
() => {
  for(const el of document.querySelectorAll('div,section,form,article')){
    const t=el.innerText||'';
    if(t.length<8||t.length>3000) continue;
    if(!/提交|确定/.test(t)) continue;
    if(!/填空|请输入|请填写/.test(t)) continue;
    const inp=el.querySelector('input[type=text],input:not([type]),textarea');
    if(inp){ return {question:t.replace(/提交|确定|填空/g,'').replace(/\s+/g,' ').trim().slice(0,300), is_fill:true, options:[]}; }
  }
  return null;
}
"""

CLICK_OPTION_JS = r"""
(letter) => {
  let target=null, score=1e9;
  for(const el of document.querySelectorAll('div,span,li,label,a,p')){
    const t=(el.innerText||'').trim();
    const m=t.match(/^([A-Da-d])\s*[.、．:：)]/);
    if(m && m[1].toUpperCase()===letter && t.length<score){ score=t.length; target=el; }
  }
  if(target){ target.click(); return true; }
  return false;
}
"""

FILL_INPUT_JS = r"""
(text) => {
  const el=document.querySelector('input[type=text],input:not([type]),textarea');
  if(!el) return false;
  el.focus();
  const proto = el.tagName==='TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
  const set = Object.getOwnPropertyDescriptor(proto,'value')?.set;
  if(set) set.call(el, text); else el.value = text;
  el.dispatchEvent(new Event('input',{bubbles:true}));
  el.dispatchEvent(new Event('change',{bubbles:true}));
  return true;
}
"""

CLICK_SUBMIT_JS = r"""
() => {
  for(const el of document.querySelectorAll('button,a,span,div')){
    const t=(el.innerText||'').trim();
    if(t && t.length<=8 && /^(提交|确定|下一题)$/.test(t)){ el.click(); return true; }
  }
  return false;
}
"""

CLICK_CONTINUE_JS = r"""
() => {
  for(const el of document.querySelectorAll('button,a,span,div')){
    const t=(el.innerText||'').trim();
    if(t && t.length<=16 && /继续播放|继续学习|继续观看|知道了|下一节/.test(t)){ el.click(); return true; }
  }
  return false;
}
"""

FEEDBACK_JS = r"""
() => {
  const body = document.body ? (document.body.innerText || '') : '';
  const m = body.match(/正确答案\s*[:：]?\s*([A-Da-d]+)/);
  const letters = m ? [...m[1].toUpperCase()].filter(c=>'ABCD'.includes(c)) : [];
  const tf = body.match(/正确答案\s*[:：]?\s*(正确|错误)/);
  return {
    letters: [...new Set(letters)],
    judge: tf ? tf[1] : null,
    wrong: /回答错误|回答不正确|答错/.test(body),
    right: /回答正确/.test(body),
  };
}
"""


# 倍速学习：与开源项目 cxmooc-tools（github.com/CodFrm/cxmooc-tools）的 icourse163 视频实现一致：
# 静音 + playbackRate 倍速 + 暂停时自动续播。学习时长按视频进度计，倍速播完即全额计入。
SPEED_JS = r"""
(speed) => {
  const collect = () => {
    let vids = [...document.querySelectorAll('video[id]')];
    if (vids.length) return vids;
    vids = [...document.querySelectorAll('video')];
    if (vids.length) return vids;
    const out = [];
    const walk = (root) => {
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) {
          for (const v of el.shadowRoot.querySelectorAll('video')) out.push(v);
          walk(el.shadowRoot);
        }
      }
    };
    walk(document);
    return out;
  };
  const vids = collect();
  const rates = [];
  for (const v of vids) {
    if (!v || v.readyState === 0) continue;
    try { v.muted = true; } catch(e) {}
    try { if (Math.abs(v.playbackRate - speed) > 0.01) v.playbackRate = speed; } catch(e) {}
    if (v.paused) { try { v.play().catch(() => {}); } catch(e) {} }
    rates.push(v.playbackRate);
  }
  return {applied: rates.length, rates: rates};
}
"""

RESTORE_SPEED_JS = r"""
() => {
  let n = 0;
  for (const v of document.querySelectorAll('video')) {
    try { v.playbackRate = 1; v.muted = false; } catch(e) {}
    n++;
  }
  return n;
}
"""


# ------------------------------------------------------------------ JS 片段（讨论区）

HAS_REPLY_BOX_JS = r"""
() => !!document.querySelector('textarea,[contenteditable="true"],input[type=text]')
"""

CLICK_DISCUSS_JS = r"""
(title) => {
  let best=null, len=1e9;
  for(const el of document.querySelectorAll('a,li,div,section,span,button')){
    const t=(el.innerText||'').trim();
    if(!t || t.length>200) continue;
    if(t.includes(title) && t.length<len){ len=t.length; best=el; }
  }
  if(best){ best.click(); return true; }
  return false;
}
"""

CHAPTER_TITLES_JS = r"""
() => {
  const pat = (t) => /^[一二三四五六七八九十百]+[、.．]/.test(t) || /^第[一二三四五六七八九十百\d]+[讲章周]/.test(t);
  const out = [], seen = new Set();
  for(const el of document.querySelectorAll('div,section,h2,h3,h4,button,a,span')){
    const t = (el.innerText||'').trim();
    if(!t || t.length > 40) continue;
    if(t.includes('\n')) continue;          // 只认单行标题（章节头）
    if(!pat(t)) continue;                    // 一、 导言上 / 第1讲 …
    if(!seen.has(t)){ seen.add(t); out.push(t); }
  }
  return out;
}
"""

DISCUSS_WITH_CHAPTER_JS = r"""
() => {
  const pat = (t) => /^[一二三四五六七八九十百]+[、.．]/.test(t) || /^第[一二三四五六七八九十百\d]+[讲章周]/.test(t);
  const out = [];
  for(const a of document.querySelectorAll('a[data-testid="course-outline-discussion-link"]')){
    const lines = (a.innerText||'').trim().split('\n').map(s=>s.trim()).filter(Boolean);
    const title = lines.filter(s => s !== '讨论').pop() || '';
    if(!title) continue;
    let ch = '';
    // 1) 优先用 data-chapter-id 精确定位章节
    const cid = a.getAttribute('data-chapter-id');
    if(cid){
      const cont = document.querySelector('[data-testid="course-outline-chapter"][data-chapter-id="'+cid+'"]')
                || document.querySelector('[data-chapter-id="'+cid+'"]');
      if(cont){
        const first = (cont.innerText||'').trim().split('\n')[0].trim();
        if(first && first.length<=60 && first !== title) ch = first;
      }
    }
    // 2) 回退：向上找短标题容器
    if(!ch){
      let p = a.parentElement;
      for(let i=0;i<10 && p;i++){
        const t = (p.innerText||'').trim();
        const first = t.split('\n')[0].trim();
        if(first && first.length<=40 && pat(first) && (t.split('\n').length > 1)){
          ch = first; break;
        }
        p = p.parentElement;
      }
    }
    out.push({title, chapter: ch || '（未分章）'});
  }
  return out;
}
"""

DOCS_WITH_CHAPTER_JS = r"""
() => {
  const pat = (t) => /^[一二三四五六七八九十百]+[、.．]/.test(t) || /^第[一二三四五六七八九十百\d]+[讲章周]/.test(t);
  const out = [];
  // 尽可能宽的文档选择器：data-unit-type=document/richText/doc/pdf，或 testid 含 document/Document，或 testid 含 unit-link 且类型不是视频/讨论
  const sel = 'a[data-unit-type="document"], a[data-unit-type="richText"], a[data-unit-type="doc"], a[data-unit-type="pdf"],'
            + ' a[data-testid*="document"], a[data-testid*="Document"], a[data-testid*="richText"],'
            + ' a[data-testid="course-outline-unit-link"]:not([data-unit-type="video"]):not([data-unit-type="discussion"])';
  for(const a of document.querySelectorAll(sel)){
    const lines = (a.innerText||'').trim().split('\n').map(s=>s.trim()).filter(Boolean);
    const title = lines.filter(s => s !== '文档').pop() || '';
    if(!title) continue;
    let ch = '';
    const cid = a.getAttribute('data-chapter-id');
    if(cid){
      const cont = document.querySelector('[data-testid="course-outline-chapter"][data-chapter-id="'+cid+'"]')
                || document.querySelector('[data-chapter-id="'+cid+'"]');
      if(cont){
        const first = (cont.innerText||'').trim().split('\n')[0].trim();
        if(first && first.length<=60 && first !== title) ch = first;
      }
    }
    if(!ch){
      let p = a.parentElement;
      for(let i=0;i<10 && p;i++){
        const t = (p.innerText||'').trim();
        const first = t.split('\n')[0].trim();
        if(first && first.length<=40 && pat(first) && (t.split('\n').length > 1)){
          ch = first; break;
        }
        p = p.parentElement;
      }
    }
    out.push({title, chapter: ch || '（未分章）'});
  }
  return out;
}
"""

OUTLINE_TEXT_JS = r"""
() => {
  const links = [...document.querySelectorAll('a[data-testid="course-outline-discussion-link"]')];
  if(!links.length) return '';
  let p = links[0].parentElement;
  while(p && p !== document.body &&
        p.querySelectorAll('a[data-testid="course-outline-discussion-link"]').length < links.length){
    p = p.parentElement;
  }
  const t = (p && p.innerText) ? p.innerText : '';
  return t.slice(0, 12000);
}
"""

CLICK_CHAPTER_JS = r"""
(title) => {
  for(const el of document.querySelectorAll('div,section,h1,h2,h3,h4,button,a,span')){
    if((el.innerText||'').trim() === title){ el.click(); return true; }
  }
  return false;
}
"""

VISIBLE_SIG_JS = r"""
() => {
  const vh = window.innerHeight || document.documentElement.clientHeight;
  const out = [];
  for(const a of document.querySelectorAll('a[data-testid="course-outline-unit-link"], a[data-testid="course-outline-discussion-link"]')){
    const r = a.getBoundingClientRect();
    if(r.bottom > 0 && r.top < vh) out.push((a.innerText||'').trim().slice(0,40));
  }
  return out.length + '#' + out.join('|');
}
"""

FILL_REPLY_JS = r"""
(text) => {
  const el = document.querySelector('.ql-editor[contenteditable="true"]')
          || document.querySelector('[contenteditable="true"]')
          || document.querySelector('textarea')
          || document.querySelector('input[type=text]');
  if(!el) return false;
  el.focus();
  if(el.tagName==='TEXTAREA'||el.tagName==='INPUT'){
    const proto=el.tagName==='TEXTAREA'?window.HTMLTextAreaElement.prototype:window.HTMLInputElement.prototype;
    const set=Object.getOwnPropertyDescriptor(proto,'value')?.set;
    if(set) set.call(el,text); else el.value=text;
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));
  } else {
    // Quill 等富文本编辑器：必须用 execCommand 写入，否则编辑器内部状态不更新（发表按钮不生效）
    document.execCommand('selectAll', false, null);
    document.execCommand('delete', false, null);
    document.execCommand('insertText', false, text);
    el.dispatchEvent(new Event('input',{bubbles:true}));
    el.dispatchEvent(new Event('change',{bubbles:true}));
  }
  return true;
}
"""

FILL_EMPTY_JS = r"""
(text) => {
  const el = document.querySelector('.ql-editor[contenteditable="true"]')
          || document.querySelector('[contenteditable="true"]')
          || document.querySelector('textarea')
          || document.querySelector('input[type=text]');
  if(!el) return true;
  const cur = (el.innerText || el.value || '').trim();
  return !cur.includes((text||'').slice(0, 16));
}
"""

CLICK_REPLY_SEND_JS = r"""
() => {
  for(const el of document.querySelectorAll('button,a,span,div')){
    const t=(el.innerText||'').trim();
    if(t && t.length<=6 && /发送|发表|回复|提交/.test(t)){ el.click(); return true; }
  }
  return false;
}
"""

DUMP_JS = r"""
() => {
  const quiz=[], cw=[];
  for(const el of document.querySelectorAll('div,section,form,li,ul,dl,article')){
    const t=el.innerText||'';
    if(t.length<8||t.length>3000) continue;
    if(!/(提交|确定)/.test(t)) continue;
    if(!/(单选题|多选题|判断题|填空题|请选择|请作答)/.test(t) && !/(^|\n)\s*[A-Da-d]\s*[.、．:：)]/.test(t)) continue;
    quiz.push(el.outerHTML.slice(0,3000));
    if(quiz.length>=2) break;
  }
  for(const el of document.querySelectorAll('div,li,section,a')){
    if(el.closest && el.closest('nav,aside,header,footer')) continue;
    const t=(el.innerText||'').trim();
    if(t.length<4||t.length>120) continue;
    if(!/讨论/.test(t)) continue;
    cw.push({tag:el.tagName, cls:(el.className||'').toString().slice(0,120), text:t.slice(0,80), html:el.outerHTML.slice(0,1500)});
    if(cw.length>=6) break;
  }
  // 所有大纲单元链接（类型 + 文本），用于诊断文档/视频/讨论等单元类型
  const units=[];
  for(const a of document.querySelectorAll('[data-testid*="course-outline"], a[data-unit-type]')){
    units.push({testid: a.getAttribute('data-testid'), type: a.getAttribute('data-unit-type'),
                text: (a.innerText||'').trim().replace(/\n/g,' ').slice(0,60),
                href: (a.getAttribute('href')||'').slice(0,90)});
    if(units.length>=40) break;
  }
  return {url: location.href, quiz, courseware: cw, units};
}
"""


# ------------------------------------------------------------------ 业务逻辑（弹题）

QUIZ_BANK = load_json(BANK_PATH, {})
LAST_QUIZ = {"key": "", "ts": 0.0}
SPEED_INFLATE = {"on": False}   # 倍速模式下：拦截进度上报请求，放大 duration（伪学习时长）


def make_progress_handler():
    """拦截 icourse163 的学习进度上报，把 duration/videoTime 放大 speed 倍 → 伪造学习时长。"""
    def handler(route):
        try:
            req = route.request
            if SPEED_INFLATE["on"] and req.method == "POST" and "content/progress" in (req.url or ""):
                raw = req.post_data or "{}"
                data = json.loads(raw)
                dur = data.get("duration")
                if isinstance(dur, (int, float)) and dur > 0:
                    factor = float(CFG.get("speed", 10))
                    total_ms = None
                    try:
                        frame = req.frame
                        if frame:
                            secs = frame.evaluate(
                                "() => { const v = document.querySelector('video[id]') || document.querySelector('video');"
                                " return v && v.duration ? v.duration : 0; }")
                            if secs:
                                total_ms = int(float(secs) * 1000)
                    except Exception:
                        pass
                    data["duration"] = int(min(dur * factor, total_ms)) if total_ms else int(dur * factor)
                    vt = data.get("videoTime")
                    if isinstance(vt, (int, float)) and total_ms:
                        data["videoTime"] = min(int(vt * factor), total_ms)
                    log("[伪时长] 上报 {}ms → {}ms（视频总长 {}ms）".format(
                        int(dur), data["duration"], total_ms if total_ms else "?"))
                body = json.dumps(data, ensure_ascii=False)
                resp = route.fetch(post_data=body)
                try:
                    txt = resp.text()
                except Exception:
                    txt = ""
                if txt:
                    log("[伪时长] 服务器响应: {}".format(txt[:160].replace("\n", " ")))
                route.fulfill(response=resp)
                return
        except Exception:
            pass
        try:
            route.continue_()
        except Exception:
            pass
    return handler


def find_quiz(page):
    """在所有 frame（主框架 + iframe）里找弹题。"""
    for fr in page.frames:
        try:
            q = fr.evaluate(DETECT_QUIZ_JS)
            if q:
                return fr, q
        except Exception:
            continue
    for fr in page.frames:
        try:
            q = fr.evaluate(DETECT_FILL_JS)
            if q:
                return fr, q
        except Exception:
            continue
    return None, None


def try_submit(fr):
    """优先用 Playwright 原生点击（可信事件），避免被页面的 isTrusted 校验忽略。"""
    for loc in (
        fr.get_by_role("button", name="提交", exact=True),
        fr.get_by_role("button", name="确定", exact=True),
        fr.locator("button:has-text('提交')"),
        fr.locator("[role=button]:has-text('提交')"),
    ):
        try:
            if loc.count() > 0:
                loc.first.click(timeout=3000)
                return True
        except Exception:
            continue
    try:
        return bool(fr.evaluate(CLICK_SUBMIT_JS))
    except Exception:
        return False


def try_continue(fr, page):
    """点“继续学习/继续播放”：原生点击会自动滚动到可见位置（应对按钮被弹窗底部裁掉）。"""
    for ctx in (fr, page):
        for loc in (
            ctx.get_by_role("button", name="继续学习", exact=True),
            ctx.get_by_role("button", name="继续播放", exact=True),
            ctx.locator("button:has-text('继续学习')"),
            ctx.locator("button:has-text('继续播放')"),
            ctx.locator("button:has-text('继续')"),
            ctx.locator("[role=button]:has-text('继续')"),
        ):
            try:
                if loc.count() > 0:
                    loc.first.click(timeout=4000)
                    return True
            except Exception:
                continue
    try:
        return bool(fr.evaluate(CLICK_CONTINUE_JS)) or bool(page.evaluate(CLICK_CONTINUE_JS))
    except Exception:
        return False


def read_feedback(fr, page):
    for ctx in (fr, page):
        try:
            r = ctx.evaluate(FEEDBACK_JS)
            if r and (r.get("letters") or r.get("judge") or r.get("wrong") or r.get("right")):
                return r
        except Exception:
            continue
    return None


def answer_quiz(page):
    fr, quiz = find_quiz(page)
    if quiz is None:
        return False, "未发现弹题"
    q = quiz["question"]
    key = norm(q)
    # 同一个弹题还在（上次提交没生效）：只重试提交，不重复选答案
    if key and key == LAST_QUIZ["key"] and time.time() - LAST_QUIZ["ts"] < 20:
        try_submit(fr)
        time.sleep(0.6)
        return False, "弹题仍在，重试提交"
    ans = QUIZ_BANK.get(key)
    if not ans:
        if quiz["is_fill"]:
            prompt = "你是中国大学MOOC视频课随堂测验答题助手。请作答下面填空题，只输出应填入的答案本身。\n题目：" + q
        else:
            opts = "\n".join("{}. {}".format(o["letter"], o["text"]) for o in quiz["options"])
            prompt = ("你是中国大学MOOC视频课随堂测验答题助手。请作答下面的选择题。\n题目：{}\n选项：\n{}\n"
                      "要求：单选只输出一个字母（如 C）；多选输出所有正确字母连写（如 ABD）；"
                      "判断题（选项为正确/错误）输出“正确”或“错误”；只输出答案本身。").format(q, opts)
        try:
            raw = llm(prompt, 100)
            log("大模型返回：{}".format(raw))
            ans = raw.strip()
            if not quiz["is_fill"]:
                # 判断题（正确/错误）不要被字母过滤掉
                if ans in ("正确", "错误", "对", "错", "√", "×", "T", "F"):
                    ans = "正确" if ans in ("正确", "对", "√", "T") else "错误"
                else:
                    letters = [o["letter"] for o in quiz["options"]]
                    ans = "".join([c for c in ans.upper() if c in "ABCD" and c in letters])
                    ans = "".join(dict.fromkeys(ans))  # 去重保序
        except Exception as e:
            log("大模型调用失败：{}".format(e), "WARN")
            ans = ""
    if not ans:
        # 防止拿不到答案时每 0.5 秒狂调大模型
        LAST_QUIZ["key"] = key
        LAST_QUIZ["ts"] = time.time()
        return False, "未能得到答案"
    if key:
        QUIZ_BANK[key] = ans
        save_json(BANK_PATH, QUIZ_BANK)

    log("题目：{}  答案：{}".format(q[:60], ans))
    if quiz["is_fill"]:
        fr.evaluate(FILL_INPUT_JS, ans)
        time.sleep(0.3)
    else:
        for ch in ans:
            if ch in "ABCD":
                fr.evaluate(CLICK_OPTION_JS, ch)
                time.sleep(0.25)
            elif ans in ("正确", "错误"):
                # 判断题：找到文本包含「正确/错误」的选项字母再点
                target = None
                for o in quiz["options"]:
                    if ans in (o.get("text") or ""):
                        target = o["letter"]
                        break
                if target:
                    fr.evaluate(CLICK_OPTION_JS, target)
                else:
                    fr.evaluate(CLICK_OPTION_JS, ans)
                break
    try_submit(fr)
    time.sleep(1.0)
    LAST_QUIZ["key"] = key
    LAST_QUIZ["ts"] = time.time()
    # 学习：读取反馈页的“正确答案”，纠正题库（保证第二次能做对）
    fb = None
    for _ in range(6):
        fb = read_feedback(fr, page)
        if fb:
            break
        time.sleep(0.5)
    if fb:
        correct = "".join(fb["letters"]) if fb.get("letters") else fb.get("judge")
        if correct:
            if correct != ans:
                QUIZ_BANK[key] = correct
                save_json(BANK_PATH, QUIZ_BANK)
                log("学习：题库已修正 {} → {}（原答案错误）".format(ans, correct))
        elif fb.get("wrong"):
            log("回答错误，但未从反馈页解析到正确答案", "WARN")
    for _ in range(8):
        if try_continue(fr, page):
            break
        time.sleep(0.6)
    return True, "已作答：" + ans


# ------------------------------------------------------------------ 业务逻辑（讨论区）

DISCUSS_DONE = load_json(DONE_PATH, {})
TRIED = set()  # 本次运行已尝试过的讨论（防止因验证失败而重复回复同一题）
DOC_TRIED = set()  # 本次运行已尝试过的文档
DOC_DONE = load_json(DOC_DONE_PATH, {})
MY_NAME = {"v": ""}


def my_username(page):
    """尝试从页面读出当前登录账号的昵称（用于判断是否已回复过）。"""
    if MY_NAME["v"]:
        return MY_NAME["v"]
    try:
        name = page.evaluate(r"""
        () => {
          const sels = ['[class*="user-name"]','[class*="userName"]','[class*="nickname"]',
                        '[class*="nickName"]','#j-user-name','.u-user-name'];
          for(const s of sels){
            for(const el of document.querySelectorAll(s)){
              const t=(el.innerText||'').trim();
              if(t && t.length>=2 && t.length<=40 && !/登录|注册/.test(t)) return t;
            }
          }
          return '';
        }
        """) or ""
    except Exception:
        name = ""
    if name:
        MY_NAME["v"] = name
    return name


def has_my_reply(page, mine):
    """判断当前讨论页里是否已经有“我”的回复。"""
    try:
        return bool(page.evaluate(r"""
        (mine) => {
          // 1) 自己的回复会带“删除/编辑”这类管理按钮（别人的回复没有）
          const btns = [...document.querySelectorAll('span,button,a,div')].filter(e => {
            const t = (e.innerText||'').trim();
            return (t === '删除' || t === '编辑') && e.getBoundingClientRect().height > 0;
          });
          if (btns.length) return true;
          // 2) 当前昵称在页面里出现多次（头像处 1 次 + 回复列表里 ≥1 次）
          if (mine) {
            const body = document.body ? document.body.innerText : '';
            const cnt = body.split(mine).length - 1;
            if (cnt >= 2) return true;
            for (const el of document.querySelectorAll('[class*="reply"],[class*="comment"],[class*="answer"]')) {
              const t = (el.innerText||'').trim();
              if (t.includes(mine) && t.length < 3000) return true;
            }
          }
          return false;
        }
        """, mine))
    except Exception:
        return False


def scroll_page(page, dy):
    try:
        page.mouse.move(700, 400)
        page.mouse.wheel(0, dy)
    except Exception:
        pass
    time.sleep(0.4)


def scroll_to_top(page):
    try:
        page.mouse.move(700, 400)
        for _ in range(25):
            page.mouse.wheel(0, -1500)
            time.sleep(0.1)
    except Exception:
        pass
    time.sleep(0.5)


def cn_to_int(s):
    """中文数字 → 整数（一~九十九）。"""
    if not s:
        return None
    cn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    if s == "十":
        return 10
    if len(s) == 1:
        return cn.get(s)
    if "十" in s:
        a, b = s.split("十", 1)
        return (cn.get(a, 0) * 10) + (cn.get(b, 0) if b else 0)
    return None


def chapter_no(ch):
    m = re.match(r"^第([一二三四五六七八九十百\d]+)", ch or "")
    if m:
        s = m.group(1)
        return int(s) if s.isdigit() else cn_to_int(s)
    m = re.match(r"^([一二三四五六七八九十百\d]+)[、.．]", ch or "")
    if m:
        s = m.group(1)
        return int(s) if s.isdigit() else cn_to_int(s)
    return None


def expand_chapters(page):
    """展开所有章节，保证讨论链接都在 DOM 里。"""
    titles = page.evaluate(CHAPTER_TITLES_JS)
    for t in titles:
        before = len(page.evaluate(DISCUSS_WITH_CHAPTER_JS))
        page.evaluate(CLICK_CHAPTER_JS, t)
        time.sleep(0.4)
        after = len(page.evaluate(DISCUSS_WITH_CHAPTER_JS))
        if after < before:   # 点一下反而折叠了 → 再点回来
            page.evaluate(CLICK_CHAPTER_JS, t)
            time.sleep(0.3)
    return len(titles)


def collect_all(page, cmd=None):
    """滚完整个大纲并展开所有章节，确保所有讨论链接都在 DOM 里。"""
    scroll_to_top(page)
    clicked = set()
    steps = 0
    while steps < 200:
        if cmd and (cmd.scan_stop or cmd.quit):
            break
        for t in page.evaluate(CHAPTER_TITLES_JS):
            if t in clicked:
                continue
            clicked.add(t)
            before = len(page.evaluate(DISCUSS_WITH_CHAPTER_JS))
            page.evaluate(CLICK_CHAPTER_JS, t)
            time.sleep(0.35)
            after = len(page.evaluate(DISCUSS_WITH_CHAPTER_JS))
            if after < before:  # 点一下反而折叠了 → 再点回来
                page.evaluate(CLICK_CHAPTER_JS, t)
                time.sleep(0.25)
        sig = page.evaluate(VISIBLE_SIG_JS)
        scroll_page(page, 500)
        sig2 = page.evaluate(VISIBLE_SIG_JS)
        if sig == sig2:
            time.sleep(0.5)
            if page.evaluate(VISIBLE_SIG_JS) == sig2:
                break
        steps += 1
    items = page.evaluate(DISCUSS_WITH_CHAPTER_JS)
    return [(it["chapter"], it["title"]) for it in items]


def _chapter_groups(page, items):
    """根据采集结果 + 大模型识别章节，返回 [(章节, [讨论标题])]。"""
    dom_titles = [t for _, t in items]
    # 1) 用大模型从完整大纲里识别章节（支持任意编号格式）
    try:
        text = page.evaluate(OUTLINE_TEXT_JS)
    except Exception:
        text = ""
    if text and len(text) >= 40:
        prompt = (
            "下面是一门在线课程“课件”页面的课程大纲文本（按页面顺序）。\n"
            "每行开头可能是条目类型（如“讨论”“视频”“文档”），也可能直接是标题。\n"
            "请识别其中的【章节标题】（编号格式可能是 一、 / 第1讲 / 1. / 第一章 / Chapter 等任意形式），"
            "并把每个“讨论”条目归到它所属的章节。\n\n"
            "大纲文本：\n" + text + "\n\n"
            "只输出 JSON（不要解释），格式：\n"
            '[{"chapter": "章节标题", "discussions": ["讨论1", "讨论2"]}, ...]\n'
            "讨论标题要和大纲中“讨论”后面的标题文字一致；无法归章的 discussion 放 chapter 为“（未分章）”。"
        )
        try:
            raw = llm(prompt, 1500)
            s = raw[raw.find("["): raw.rfind("]") + 1]
            data = json.loads(s)
            by_norm = {norm(t): t for t in dom_titles}
            groups, used = [], set()
            for item in data:
                if not isinstance(item, dict):
                    continue
                ch = str(item.get("chapter") or "（未分章）")
                resolved = []
                for d in (item.get("discussions") or []):
                    nd = norm(str(d))
                    t = by_norm.get(nd)
                    if not t:
                        for k, v in by_norm.items():
                            if k and (k in nd or nd in k):
                                t = v
                                break
                    if t and t not in used:
                        used.add(t)
                        resolved.append(t)
                if resolved:
                    groups.append((ch, resolved))
            rest = [t for t in dom_titles if t not in used]
            if rest:
                groups.append(("（未分章）", rest))
            if groups:
                log("大模型已识别章节结构（{} 章）".format(len(groups)))
                return groups
        except Exception as e:
            log("大模型章节识别失败，改用采集顺序分组：{}".format(e), "WARN")
    # 2) 回退：按采集时的章节归属分组
    order, gmap = [], {}
    for ch, title in items:
        if ch not in gmap:
            gmap[ch] = []
            order.append(ch)
        if title not in gmap[ch]:
            gmap[ch].append(title)
    return [(ch, gmap[ch]) for ch in order]


def try_reply_send(page):
    """用 Playwright 原生点击（可信事件）点“发表回复”。"""
    for loc in (
        page.get_by_role("button", name="发表回复", exact=True),
        page.get_by_role("button", name="发表", exact=True),
        page.locator("button:has-text('发表回复')"),
        page.locator("button:has-text('发表')"),
        page.locator("button:has-text('发送')"),
        page.locator("[role=button]:has-text('发表回复')"),
    ):
        try:
            if loc.count() > 0:
                loc.first.click(timeout=4000)
                return True
        except Exception:
            continue
    try:
        return bool(page.evaluate(CLICK_REPLY_SEND_JS))
    except Exception:
        return False


def reply_count(page):
    """读取讨论页“共 N 个回复”里的 N。"""
    try:
        t = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
        m = re.search(r"共\s*(\d+)\s*个回复", t)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def process_discussion(page, title, cmd=None):
    """进入一个讨论并回复。
    返回状态：ok / unverified / notfound / nopage / nobox / stopped（用户已停止）/ limit（回复已达上限）
    """
    try:
        link = page.locator('a[data-testid="course-outline-discussion-link"]').filter(has_text=title).first
        link.click(timeout=5000)
    except Exception:
        if not page.evaluate(CLICK_DISCUSS_JS, title):
            log("找不到讨论条目：{}".format(title), "WARN")
            return "notfound"
    time.sleep(2.5)
    if not page.evaluate(HAS_REPLY_BOX_JS):
        log("未能进入讨论页：{}".format(title), "WARN")
        try:
            page.go_back()
        except Exception:
            pass
        time.sleep(1.5)
        return "nopage"
    # 已完成检测：页面里已有“我”的回复就跳过（防止记录丢失后重复回复）
    if CFG.get("discuss_skip_existing", True):
        try:
            mine = my_username(page)
            if has_my_reply(page, mine):
                log("检测到「{}」已有我的回复，跳过".format(title))
                DISCUSS_DONE[norm(title)] = {"title": title,
                                             "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                             "ok": True, "skipped": True}
                save_json(DONE_PATH, DISCUSS_DONE)
                try:
                    page.go_back()
                except Exception:
                    pass
                time.sleep(1.2)
                return "ok"
        except Exception:
            pass
    # 生成回复前检查是否已要求停止
    if cmd and (cmd.scan_stop or cmd.quit):
        try:
            page.go_back()
        except Exception:
            pass
        return "stopped"
    try:
        ans = llm("你是中国大学MOOC课程的讨论区学生，请针对下面的讨论题写一段120~200字的中文回复，"
                  "观点明确、结合课程、表达自然，只输出回复正文。\n讨论题：" + title, 600)
    except Exception as e:
        log("大模型失败：{}".format(e), "WARN")
        try:
            page.go_back()
        except Exception:
            pass
        time.sleep(1.5)
        return "nobox"
    n_before = reply_count(page)
    if not page.evaluate(FILL_REPLY_JS, ans):
        log("未找到可写入的回复框", "WARN")
        try:
            page.go_back()
        except Exception:
            pass
        time.sleep(1.5)
        return "nobox"
    # 提交前再次检查：用户若已停止，绝不点提交（避免停止后还发帖）
    if cmd and (cmd.scan_stop or cmd.quit):
        log("已停止，未提交回复：「{}」".format(title))
        try:
            page.go_back()
        except Exception:
            pass
        return "stopped"
    time.sleep(0.5)
    try_reply_send(page)
    time.sleep(2.5)
    body = ""
    try:
        body = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception:
        pass
    toast = bool(re.search(r"发表成功|发布成功|回复成功|提交成功", body))
    limit = bool(re.search(r"已达上限|达到上限|次数已满|超出.*上限|不能再回复|无法回复|回复失败|发送失败", body))
    cleared = False
    try:
        cleared = bool(page.evaluate(FILL_EMPTY_JS, ans))
    except Exception:
        cleared = False
    n_after = reply_count(page)
    more = (n_before is not None and n_after is not None and n_after > n_before)
    if limit:
        log("检测到回复次数已达上限，停止后续回复（当前讨论：{}）".format(title), "WARN")
        try:
            page.go_back()
        except Exception:
            pass
        time.sleep(1.2)
        return "limit"
    success = toast or cleared or more
    if success:
        log("回复「{}」（{}字）✓".format(title, len(ans)))
    else:
        log("回复「{}」（{}字）已提交，但未能确认（为避免重复不再重试）".format(title, len(ans)), "WARN")
    try:
        page.go_back()
    except Exception:
        pass
    time.sleep(1.5)
    return "ok" if success else "unverified"


def scan_discussions(page, cmd=None):
    log("扫描课件区讨论（逐章）…")
    items = collect_all(page, cmd)
    # 找不到时多扫几次再下结论
    for _ in range(3):
        if cmd and (cmd.scan_stop or cmd.quit):
            break
        if items:
            break
        time.sleep(0.8)
        items = collect_all(page, cmd)
    if cmd and (cmd.scan_stop or cmd.quit):
        log("讨论模式已关闭，扫描停止")
        return 0
    if not items:
        log("课件区没找到讨论条目（已重复确认）", "WARN")
        return 0

    groups = _chapter_groups(page, items)
    processed = 0
    skipped_existing = 0
    failed = {}          # 标题 -> 失败原因
    total_found = sum(len(v) for _, v in groups)

    def handle_item(title):
        """处理一条讨论，返回 ok / fail / stopped / limit / done。"""
        nonlocal processed
        key = norm(title)
        if key in DISCUSS_DONE and DISCUSS_DONE[key].get("ok"):
            return "done"
        TRIED.add(key)
        st = process_discussion(page, title, cmd)
        if st == "notfound":
            # 章节可能被折叠：展开后重试一次（此时还没提交任何内容，安全）
            expand_chapters(page)
            time.sleep(0.4)
            st = process_discussion(page, title, cmd)
        if st in ("stopped", "limit"):
            return st
        if st in ("ok", "unverified"):
            entry = {"title": title,
                     "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                     "ok": True}
            if st == "unverified":
                entry["unverified"] = True
            DISCUSS_DONE[key] = entry
            save_json(DONE_PATH, DISCUSS_DONE)
            processed += 1
            failed.pop(title, None)
            return "ok"
        failed[title] = st
        return "fail"

    # 第 1 轮：按章节逐个处理
    for ch, titles in groups:
        if cmd and (cmd.scan_stop or cmd.quit):
            log("讨论模式已关闭，扫描停止")
            return processed
        n = chapter_no(ch)
        prefix = "第{}章".format(n) if n else "章节"
        ch_done = 0
        log("{}「{}」：{} 个讨论".format(prefix, ch, len(titles)))
        for title in titles:
            if cmd and (cmd.scan_stop or cmd.quit):
                log("讨论模式已关闭，扫描停止")
                return processed
            key = norm(title)
            if key in DISCUSS_DONE and DISCUSS_DONE[key].get("ok"):
                ch_done += 1
                skipped_existing += 1
                continue
            if key in TRIED:
                continue
            r = handle_item(title)
            if r in ("stopped", "limit"):
                log("回复次数已达上限，扫描停止" if r == "limit" else "讨论模式已关闭，扫描停止")
                return processed
            if r == "ok":
                ch_done += 1
        log("{}「{}」完成：{}/{}".format(prefix, ch, ch_done, len(titles)))

    # 第 2、3 轮：只补做失败的（自动兜住"有些没做"的情况）
    for rn in (2, 3):
        if not failed:
            break
        if cmd and (cmd.scan_stop or cmd.quit):
            return processed
        log("==== 补做第 {} 轮：还有 {} 个未完成 ====".format(rn, len(failed)))
        for title in list(failed.keys()):
            if cmd and (cmd.scan_stop or cmd.quit):
                log("讨论模式已关闭，扫描停止")
                return processed
            r = handle_item(title)
            if r in ("stopped", "limit"):
                log("回复次数已达上限，扫描停止" if r == "limit" else "讨论模式已关闭，扫描停止")
                return processed

    # 总结
    log("==== 讨论处理总结 ====")
    log("发现 {} 个讨论：成功 {} 个，之前已完成跳过 {} 个，本次未完成 {} 个".format(
        total_found, processed, skipped_existing, len(failed)))
    if failed:
        for t, why in list(failed.items())[:20]:
            log("  ✗ [{}] {}".format(why, t))
        log("（未完成的不会记入完成记录，下次开启会再次尝试）")
    log("======================")
    return processed


# ------------------------------------------------------------------ 文档浏览（超神自动看文档）

def collect_docs(page, cmd=None):
    """从顶部往下滚并展开所有章节，收集文档条目，返回 [(章节, 标题)]。"""
    # 快速判断：当前页面有没有课件大纲（没有就直接返回，避免空转）
    try:
        has_outline = page.evaluate("() => document.querySelectorAll('[data-testid*=\"course-outline\"]').length")
    except Exception:
        has_outline = 0
    if not has_outline:
        return []
    scroll_to_top(page)
    clicked = set()
    seen = set()
    found = []
    steps = 0
    while steps < 200:
        if cmd and (cmd.doc_scan_stop or cmd.quit):
            break
        for t in page.evaluate(CHAPTER_TITLES_JS):
            if t in clicked:
                continue
            clicked.add(t)
            before = len(page.evaluate(DOCS_WITH_CHAPTER_JS))
            page.evaluate(CLICK_CHAPTER_JS, t)
            time.sleep(0.35)
            after = len(page.evaluate(DOCS_WITH_CHAPTER_JS))
            if after < before:  # 点一下反而折叠了 → 再点回来
                page.evaluate(CLICK_CHAPTER_JS, t)
                time.sleep(0.25)
        for it in page.evaluate(DOCS_WITH_CHAPTER_JS):
            if it["title"] not in seen:
                seen.add(it["title"])
                found.append((it["chapter"], it["title"]))
        if steps % 8 == 0:
            log("盘点中…已滚 {} 屏，发现 {} 个文档".format(steps, len(found)))
        sig = page.evaluate(VISIBLE_SIG_JS)
        scroll_page(page, 500)
        sig2 = page.evaluate(VISIBLE_SIG_JS)
        if sig == sig2:
            time.sleep(0.5)
            if page.evaluate(VISIBLE_SIG_JS) == sig2:
                break
        steps += 1
    return found


def process_document(page, title, cmd=None):
    """点进文档，等待加载后返回，即视为完成。返回 ok / notfound / stopped。"""
    try:
        link = page.locator('a[data-unit-type="document"], a[data-unit-type="richText"],'
                            ' a[data-testid="course-outline-document-link"]').filter(has_text=title).first
        link.click(timeout=5000)
    except Exception:
        if not page.evaluate(CLICK_DISCUSS_JS, title):
            log("找不到文档条目：{}".format(title), "WARN")
            return "notfound"
    time.sleep(2.5)
    try:
        page.go_back()
    except Exception:
        pass
    time.sleep(1.2)
    return "ok"


def scan_documents(page, cmd=None):
    log("扫描课件区文档（逐章）…")
    found = collect_docs(page, cmd)
    for _ in range(3):
        if cmd and (cmd.doc_scan_stop or cmd.quit):
            break
        if found:
            break
        time.sleep(0.8)
        found = collect_docs(page, cmd)
    if cmd and (cmd.doc_scan_stop or cmd.quit):
        log("文档模式已关闭，扫描停止")
        return 0
    if not found:
        try:
            u = page.url or ""
        except Exception:
            u = ""
        if "/mooc/learn/" not in u:
            log("当前不在课件页面（{}），请先打开课程课件页".format(u[:70]), "WARN")
        else:
            log("课件区没找到文档条目（该课程可能没有文档单元）", "WARN")
        return 0

    # 阶段二：回顶部，从第一章开始逐个点开再退出
    scroll_to_top(page)
    order, gmap = [], {}
    for ch, title in found:
        if ch not in gmap:
            gmap[ch] = []
            order.append(ch)
        if title not in gmap[ch]:
            gmap[ch].append(title)

    # 盘点总结：每个章节各有多少个文档
    log("==== 文档盘点总结 ====")
    log("共 {} 个章节，合计 {} 个文档".format(len(order), len(found)))
    for ch in order:
        log("  {} → {} 个".format(ch, len(gmap[ch])))
    log("======================")

    processed = 0
    skipped_existing = 0
    failed = {}
    total_found = sum(len(v) for v in gmap.values())

    def handle_doc(title):
        nonlocal processed
        key = norm(title)
        if key in DOC_DONE and DOC_DONE[key].get("ok"):
            return "done"
        DOC_TRIED.add(key)
        st = process_document(page, title, cmd)
        if st == "notfound":
            expand_chapters(page)
            time.sleep(0.4)
            st = process_document(page, title, cmd)
        if st == "stopped":
            return st
        if st == "ok":
            DOC_DONE[key] = {"title": title,
                             "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             "ok": True}
            save_json(DOC_DONE_PATH, DOC_DONE)
            processed += 1
            failed.pop(title, None)
            return "ok"
        failed[title] = st
        return "fail"

    for ch in order:
        if cmd and (cmd.doc_scan_stop or cmd.quit):
            log("文档模式已关闭，扫描停止")
            return processed
        titles = gmap[ch]
        n = chapter_no(ch)
        prefix = "第{}章".format(n) if n else "章节"
        ch_done = 0
        log("{}「{}」：{} 个文档".format(prefix, ch, len(titles)))
        for title in titles:
            if cmd and (cmd.doc_scan_stop or cmd.quit):
                log("文档模式已关闭，扫描停止")
                return processed
            key = norm(title)
            if key in DOC_DONE and DOC_DONE[key].get("ok"):
                ch_done += 1
                skipped_existing += 1
                continue
            if key in DOC_TRIED:
                continue
            r = handle_doc(title)
            if r == "stopped":
                log("文档模式已关闭，扫描停止")
                return processed
            if r == "ok":
                ch_done += 1
        log("{}「{}」完成：{}/{}".format(prefix, ch, ch_done, len(titles)))

    # 补做：失败的文档再试最多 2 轮
    for rn in (2, 3):
        if not failed:
            break
        if cmd and (cmd.doc_scan_stop or cmd.quit):
            return processed
        log("==== 文档补做第 {} 轮：还有 {} 个未完成 ====".format(rn, len(failed)))
        for title in list(failed.keys()):
            if cmd and (cmd.doc_scan_stop or cmd.quit):
                log("文档模式已关闭，扫描停止")
                return processed
            r = handle_doc(title)
            if r == "stopped":
                log("文档模式已关闭，扫描停止")
                return processed

    log("==== 文档处理总结 ====")
    log("发现 {} 个文档：成功 {} 个，之前已完成跳过 {} 个，本次未完成 {} 个".format(
        total_found, processed, skipped_existing, len(failed)))
    if failed:
        for t, why in list(failed.items())[:20]:
            log("  ✗ [{}] {}".format(why, t))
    log("======================")
    return processed


# ------------------------------------------------------------------ 通用

def dump_page(ctx):
    lines = []
    for p in list(ctx.pages):
        for fr in p.frames:
            try:
                r = fr.evaluate(DUMP_JS)
                lines.append("==== PAGE: " + (p.url or "?") + " | FRAME: " + (fr.url or "about:blank"))
                lines.append(json.dumps(r, ensure_ascii=False, indent=1))
            except Exception as e:
                lines.append("==== PAGE: " + (p.url or "?") + " | FRAME: " + (fr.url or "?")
                             + " (error: " + str(e) + ")")
    out = BASE / "debug_dump.txt"
    try:
        out.write_text("\n".join(lines), encoding="utf-8")
        log("已导出页面结构到：" + str(out))
    except Exception as e:
        log("导出失败：" + str(e), "WARN")


def visible_page(ctx):
    for p in reversed(list(ctx.pages)):
        try:
            if p.evaluate("document.visibilityState") == "visible":
                return p
        except Exception:
            pass
    pages = list(ctx.pages)
    return pages[-1] if pages else None


def courseware_page(ctx):
    """优先返回课程课件页（/mooc/learn/…），找不到才退回可见页。"""
    pages = list(ctx.pages)
    for p in reversed(pages):
        try:
            if "/mooc/learn/" in (p.url or ""):
                return p
        except Exception:
            pass
    return visible_page(ctx)


# ------------------------------------------------------------------ 主循环

class Cmd:
    def __init__(self):
        self.discuss = bool(CFG.get("discuss_enabled"))
        self.doc = False
        self.quiz = bool(CFG.get("quiz_auto"))
        self.speed = False
        self.quit = False
        self.scan = False
        self.scan_stop = False
        self.doc_scan_stop = False
        self.dump = False
        self.lock = threading.Lock()

    def apply(self, key):
        with self.lock:
            if key == "k":
                self.quiz = not self.quiz
                if not self.quiz:
                    self.speed = False   # 倍速是弹题的子功能：关闭弹题时一并关闭倍速
                return "视频弹题自动作答已" + ("开启 ✔" if self.quiz else "关闭 ✘")
            if key == "b":
                if not self.quiz:
                    return "倍速学习需要先开启视频弹题功能（按 k）"
                self.speed = not self.speed
                if self.speed:
                    return "倍速学习已开启 ✔（x{} 倍速 + 伪造时长）".format(CFG.get("speed", 10))
                return "倍速学习已关闭 ✘（恢复正常速度）"
            if key in ("d", "t"):
                self.discuss = not self.discuss
                self.scan_stop = not self.discuss   # 关闭时通知正在跑的扫描立即停
                if self.discuss:
                    return "「超神自动做讨论」已开启 ✔（视频弹题识别已自动暂停）"
                return "「超神自动做讨论」已关闭 ✘（视频弹题识别已恢复）"
            if key == "n":
                self.doc = not self.doc
                self.doc_scan_stop = not self.doc   # 关闭时通知正在跑的文档扫描立即停
                return "「超神自动看文档」已" + ("开启 ✔" if self.doc else "关闭 ✘")
            if key == "s":
                self.scan = True
                self.scan_stop = False
                return "已触发讨论区扫描"
            if key == "x":
                self.dump = True
                return "已触发页面结构导出"
            if key == "q":
                self.quit = True
                return "退出"
            return None


def reader(cmd):
    while True:
        try:
            k = input().strip().lower()
        except EOFError:
            break
        if not k:
            continue
        msg = cmd.apply(k)
        if msg:
            log(msg)
        if cmd.quit:
            break


def main():
    # 每次启动清空日志文件
    try:
        LOG_PATH.write_text("", encoding="utf-8")
    except Exception:
        pass
    if not acquire_instance_lock():
        return
    clean_session_files()
    log("正在启动浏览器（{}）…".format(CFG["browser"]))
    with sync_playwright() as p:
        channels = [CFG["browser"]]
        for alt in ("msedge", "chrome"):
            if alt not in channels:
                channels.append(alt)
        ctx = None
        last_err = None
        for ch in channels:
            try:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(BASE / CFG["user_data_dir"]),
                    channel=ch,
                    headless=False,
                    viewport=None,
                    ignore_default_args=["--no-sandbox"],
                    args=["--no-first-run", "--disable-popup-blocking"],
                )
                log("已启动浏览器：{}".format(ch))
                break
            except Exception as e:
                last_err = e
                msg = str(e)
                if "ProcessSingleton" in msg or "already in use" in msg:
                    log("浏览器配置正在被占用：可能上次的浏览器窗口/run.bat 还开着。请全部关闭后重新运行。", "ERROR")
                    release_instance_lock()
                    return
                log("启动 {} 失败：{}".format(ch, e), "WARN")
        if ctx is None:
            log("无法启动浏览器：{}".format(last_err), "ERROR")
            log("请确认已安装 Edge 或 Chrome；可在 config.json 修改 browser 字段", "ERROR")
            release_instance_lock()
            return

        def _on_new_page(p):
            log("[新标签页] 已打开")
            try:
                p.on("close", lambda: log("[标签页] 已关闭"))
            except Exception:
                pass

        try:
            ctx.on("page", _on_new_page)
        except Exception:
            pass

        try:
            page.bring_to_front()   # 防止窗口在后台被浏览器节流拖慢
        except Exception:
            pass
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        ICP = "https://www.icourse163.org/home.htm"
        try:
            page.goto(ICP, wait_until="domcontentloaded", timeout=30000)
            log("已打开中国大学MOOC个人中心：" + ICP)
            # 登录态同步页负责写 Cookie：先等它自然跳走（通常 3~5 秒），跳过会导致后续页面数据加载失败
            t_end = time.time() + 6
            while time.time() < t_end:
                try:
                    u = page.url or ""
                except Exception:
                    break
                if "changeCookie" not in u:
                    break
                time.sleep(0.3)
            try:
                u = page.url or ""
            except Exception:
                u = ""
            if "changeCookie" in u:
                target = decode_return_url(u) or "https://www.icourse163.org/home.htm"
                log("[页面] 登录态同步页超过 6 秒未跳转，直接打开：{}".format(target[:80]))
                page.goto(target, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            log("打开首页失败：{}（请手动在地址栏输入 {}）".format(e, ICP), "WARN")
        log("已打开专用浏览器窗口：首次使用请登录中国大学MOOC，登录状态会记住，下次直接打开。")
        log("控制台命令：k 开关视频弹题 | b 开关倍速学习 | d/t 开关讨论功能 | s 扫描讨论区 | x 导出 | q 退出")
        log("视频弹题自动作答当前：{}".format("开启" if CFG.get("quiz_auto") else "关闭"))
        log("「超神自动做讨论」当前：{}（开启时视频弹题识别会自动暂停）".format(
            "关闭" if not CFG.get("discuss_enabled") else "开启"))

        cmd = Cmd()
        threading.Thread(target=reader, args=(cmd,), daemon=True).start()

        last_page_check = 0.0
        last_doc_check = 0.0
        last_beat = 0.0
        speed_was_on = False
        last_urls = {}
        last_recover = 0.0
        blank_since = {}
        last_mooc_url = None
        page_ready = {}
        cookie_since = {}
        progress_route_mounted = False
        while not cmd.quit:
            now = time.time()
            # 所有标签页都关了（浏览器窗口被关掉）→ 尝试重新打开，保持程序可用
            if not list(ctx.pages) and now - last_recover > 10:
                last_recover = now
                log("所有标签页都已关闭（浏览器窗口被关了？），尝试重新打开…", "WARN")
                try:
                    np = ctx.new_page()
                    np.goto("https://www.icourse163.org/", wait_until="domcontentloaded", timeout=30000)
                    log("已重新打开标签页")
                except Exception as e:
                    log("重新打开失败：{}".format(e), "WARN")

            # 页面切换精确日志 + 空白页兜底（0.5 秒粒度）
            for p in list(ctx.pages):
                try:
                    u = p.url or ""
                except Exception:
                    continue
                if last_urls.get(id(p)) != u:
                    last_urls[id(p)] = u
                    blank_since.pop(id(p), None)
                    if u.startswith("about:blank"):
                        log("[页面] 新标签页空白，等待网站跳转…")
                    elif "changeCookie" in u:
                        log("[页面] 登录态同步中（changeCookie，网站自身重定向）…")
                    else:
                        log("[页面] {}".format(u[:120]))
                # 登录态同步页超过 8 秒仍不跳转才替它跳（正常情况下它会自己跳并写好 Cookie）
                if "changeCookie" in u:
                    t0 = cookie_since.setdefault(id(p), now)
                    if now - t0 > 6:
                        cookie_since.pop(id(p), None)
                        target = decode_return_url(u)
                        if target:
                            if target.rstrip("/") == "https://www.icourse163.org":
                                target = "https://www.icourse163.org/home.htm"
                            log("[页面] 登录态同步页卡住，直接打开：{}".format(target[:80]))
                            try:
                                p.goto(target, wait_until="domcontentloaded", timeout=30000)
                            except Exception as e:
                                log("直接打开失败：{}".format(e), "WARN")
                else:
                    cookie_since.pop(id(p), None)
                if u.startswith("about:blank"):
                    t0 = blank_since.setdefault(id(p), now)
                    if now - t0 > 6:
                        blank_since.pop(id(p), None)
                        target = last_mooc_url or "https://www.icourse163.org/"
                        log("[页面] 空白页超过 6 秒，自动打开：{}".format(target[:80]))
                        try:
                            p.goto(target, wait_until="domcontentloaded", timeout=30000)
                        except Exception as e:
                            log("自动打开失败：{}".format(e), "WARN")
                elif "icourse163.org" in u:
                    last_mooc_url = u
                # 课程页渲染计时（白屏到底持续多久）
                if "/mooc/learn/" in u:
                    key = id(p)
                    st = page_ready.get(key)
                    if st is None:
                        page_ready[key] = {"t0": now, "done": False}
                    elif not st["done"]:
                        try:
                            n = p.evaluate("() => document.body ? document.body.innerText.length : 0")
                        except Exception:
                            n = 0
                        if n and n > 200:
                            st["done"] = True
                            log("[页面] 课程页渲染完成（白屏 {:.1f} 秒）".format(now - st["t0"]))
            with cmd.lock:
                discuss_on = cmd.discuss
                doc_on = cmd.doc
                quiz_on = cmd.quiz
                speed_on = cmd.speed
            SPEED_INFLATE["on"] = speed_on   # 倍速模式下才放大上报时长
            # 拦截路由平时不挂载（会拖慢所有请求），只在倍速模式挂/卸
            if speed_on and not progress_route_mounted:
                try:
                    ctx.route("**/learn/content/progress*", make_progress_handler())
                    progress_route_mounted = True
                    log("倍速模式：已挂载时长上报拦截")
                except Exception:
                    pass
            elif not speed_on and progress_route_mounted:
                try:
                    ctx.unroute("**/learn/content/progress*")
                    progress_route_mounted = False
                except Exception:
                    pass
            # 视频弹题：k 键开关；讨论模式开启时暂停
            if quiz_on and not discuss_on:
                for p in list(ctx.pages):
                    try:
                        ok, msg = answer_quiz(p)
                    except Exception:
                        continue
                    if ok:
                        log(msg)
                        time.sleep(3)
                        break

            if now - last_beat > 15:
                last_beat = now
                try:
                    vp = visible_page(ctx)
                    url = vp.url if vp else "?"
                except Exception:
                    url = "?"
                pages = list(ctx.pages)
                blanks = [p for p in pages if (p.url or "").startswith("about:blank")]
                log("监听中…（弹题{}｜讨论{}｜文档{}｜倍速{}，共 {} 个标签页{}，活动页：{}）".format(
                    "开" if quiz_on else "关",
                    "开" if discuss_on else "关",
                    "开" if doc_on else "关",
                    "开" if speed_on else "关",
                    len(pages),
                    "，其中 {} 个空白页(about:blank)".format(len(blanks)) if blanks else "",
                    url[:70]))

            # 倍速学习：b 键开关（对每个标签页/iframe 里的视频应用倍速 + 伪造时长）
            if speed_on:
                n_total = 0
                rates_all = []
                for p in list(ctx.pages):
                    for fr in p.frames:
                        try:
                            r = fr.evaluate(SPEED_JS, CFG.get("speed", 10))
                            if isinstance(r, dict):
                                n_total += int(r.get("applied") or 0)
                                rates_all += list(r.get("rates") or [])
                        except Exception:
                            pass
                if not speed_was_on:
                    log("倍速学习已应用：{} 个视频（目标 x{}，实际倍速 {}）".format(
                        n_total, CFG.get("speed", 10), rates_all[:5]))
                    if n_total == 0:
                        log("当前页面没找到 <video>，请确认已打开视频播放页", "WARN")
            elif speed_was_on:
                for p in list(ctx.pages):
                    for fr in p.frames:
                        try:
                            fr.evaluate(RESTORE_SPEED_JS)
                        except Exception:
                            pass
            speed_was_on = speed_on

            # 讨论区：开启后，在课件页自动扫（每 20 秒检查一次）+ 手动 s
            with cmd.lock:
                do_scan = cmd.scan
                cmd.scan = False
                do_dump = cmd.dump
                cmd.dump = False
            if do_dump:
                dump_page(ctx)
            if do_scan or (discuss_on and time.time() - last_page_check > 20):
                last_page_check = time.time()
                try:
                    vp = courseware_page(ctx)
                    if vp:
                        scan_discussions(vp, cmd)
                except Exception as e:
                    log("讨论扫描异常：{}".format(e), "WARN")

            # 文档：开启后，在课件页自动扫（每 20 秒检查一次）
            if doc_on and time.time() - last_doc_check > 20:
                last_doc_check = time.time()
                try:
                    vp = courseware_page(ctx)
                    if vp:
                        scan_documents(vp, cmd)
                except Exception as e:
                    log("文档扫描异常：{}".format(e), "WARN")

            time.sleep(float(CFG.get("poll_interval_sec", 0.5)))

        ctx.close()
    release_instance_lock()
    log("已退出")


if __name__ == "__main__":
    main()
