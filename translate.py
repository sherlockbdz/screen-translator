# -*- coding: utf-8 -*-
"""免费在线翻译模块：多源可插拔 + 自动兜底 + 熔断冷却 + 本地缓存。

内置免费源（均不需要注册 / API Key）：
  bing       Bing 网页版翻译（cn.bing.com，国内首选）
  tencent    腾讯 TranSmart 交互翻译（transmart.qq.com，国内可用）
  mymemory   MyMemory 公共接口（已验证稳定，限额较低）
  google     谷歌翻译网页接口（国内一般需要代理）
  libre      LibreTranslate（需在 config.json 的 libre_urls 里填实例地址，可自建）
  openai     OpenAI 兼容接口（需在 config.json 的 openai 里填 base_url / api_key / model，可选）

熔断：某个源失败后进入冷却期（默认 180 秒），期间直接跳过它；上次成功的源会优先尝试。

自测：  python translate.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

DEFAULT_PROVIDERS = ("bing", "tencent", "mymemory", "google")
OPTIONAL_PROVIDERS = ("libre", "openai")

# 各源的目标语言代码
BING_TARGETS = {
    "zh-CN": "zh-Hans", "zh": "zh-Hans", "zh-TW": "zh-Hant",
    "en": "en", "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
}
TENCENT_TARGETS = {
    "zh-CN": "zh", "zh": "zh", "zh-TW": "zh-TW",
    "en": "en", "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
}
GOOGLE_TARGETS = {
    "zh-CN": "zh-CN", "zh": "zh-CN", "zh-TW": "zh-TW",
    "en": "en", "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
}
MYMEMORY_TARGETS = {
    "zh-CN": "zh-CN", "zh": "zh-CN", "zh-TW": "zh-TW",
    "en": "en-GB", "ja": "ja-JP", "ko": "ko-KR", "fr": "fr-FR", "de": "de-DE", "es": "es-ES", "ru": "ru-RU",
}
LIBRE_TARGETS = {
    "zh-CN": "zh", "zh": "zh", "zh-TW": "zh", "en": "en", "ja": "ja",
    "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
}

LANG_NAMES = {
    "zh-CN": "Simplified Chinese", "zh": "Simplified Chinese", "zh-TW": "Traditional Chinese",
    "en": "English", "ja": "Japanese", "ko": "Korean", "fr": "French",
    "de": "German", "es": "Spanish", "ru": "Russian",
}

_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


class ProviderError(Exception):
    """单个翻译源失败（会继续尝试下一个源）。"""


class TranslationError(Exception):
    """所有翻译源都失败了。"""


@dataclass
class Translation:
    text: str
    provider: str = ""
    detected: str | None = None
    cached: bool = False


def guess_lang(text: str) -> str:
    """按字符集粗略判断语言，仅用于给 MyMemory 这种必须指定源语言的接口。"""
    if _KANA_RE.search(text):
        return "ja"
    if _HANGUL_RE.search(text):
        return "ko"
    if _CJK_RE.search(text):
        return "zh"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return "auto"


def is_probably_chinese(text: str) -> bool:
    """判断文本是否已经是中文（不含假名/谚文，且汉字占比够高），用于跳过中→中。"""
    if _KANA_RE.search(text) or _HANGUL_RE.search(text):
        return False
    cjk = len(_CJK_RE.findall(text))
    letters = len(re.findall(r"[A-Za-z]", text))
    return cjk > 0 and cjk >= letters * 0.3


def _jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return float(data.get("exp", 0))
    except Exception:
        return 0.0


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _split_chunks(text: str, limit: int = 450) -> list[str]:
    """MyMemory 单次请求约 500 字符上限，按句/词切成小段。"""
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ""
    for piece in re.split(r"(?<=[.!?。！？；;])\s*|\s+", text):
        if not piece:
            continue
        if len(cur) + len(piece) + 1 > limit and cur:
            chunks.append(cur.strip())
            cur = piece
        else:
            cur = f"{cur} {piece}".strip()
    if cur:
        chunks.append(cur.strip())
    return chunks


class Translator:
    def __init__(self, providers=None, target: str = "zh-CN", timeout: float = 4.0,
                 cache_path: str | None = None, cache_size: int = 800,
                 libre_urls=None, libre_api_key: str = "", openai_config=None,
                 cooldown_seconds: float = 180.0, ai_wait: float = 2.2):
        base = list(providers) if providers else list(DEFAULT_PROVIDERS)
        opt: list[str] = []
        if libre_urls:
            base.append("libre")
            opt.append("libre")
        if openai_config and openai_config.get("base_url") and openai_config.get("model"):
            base.append("openai")
            opt.append("openai")
        # 去重保序，过滤未知源与未配置的可选源
        seen, ordered = set(), []
        for name in base + opt:
            if name not in seen and hasattr(self, "_" + name):
                seen.add(name)
                ordered.append(name)
        self.providers = tuple(ordered)
        self.default_target = target
        self.timeout = timeout
        self.cache_path = cache_path
        self.libre_api_key = libre_api_key or ""
        self.cache_size = cache_size
        self.libre_urls = list(libre_urls or [])
        self.openai_config = dict(openai_config or {})
        self.cooldown_seconds = cooldown_seconds
        self.session = requests.Session()
        # 复用连接（keep-alive），避免每次翻译都重新握手，能省下 1~2 秒
        adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=0)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        self.race = True  # True：可用源并发竞速，最先成功的胜出；False：按顺序逐个尝试
        # 配置了 openai（AI）后：先单独请求 AI，等 ai_wait 秒仍没回来就并发启动普通源，谁先成功用谁
        self.ai_wait = float(ai_wait)
        self.last_errors: list[str] = []
        self._cache: "OrderedDict[str, dict]" = OrderedDict()
        self._dirty = False
        self._last_save = 0.0
        self._cooldown: dict[str, float] = {}
        self._preferred: str | None = None
        self._bing_state: dict | None = None
        self._load_cache()

    # ------------------------------------------------------------------ cache
    def _load_cache(self):
        if not self.cache_path or not os.path.exists(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in list(data.items())[-self.cache_size:]:
                    if isinstance(v, dict) and v.get("t"):
                        self._cache[k] = v
        except Exception:
            pass

    @staticmethod
    def _key(text: str, src: str, tgt: str) -> str:
        return hashlib.sha1(f"{src}|{tgt}|{text}".encode("utf-8")).hexdigest()

    def _cache_put(self, key: str, value: dict):
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        self._dirty = True
        now = time.time()
        if now - self._last_save >= 3.0:
            self.save()

    def save(self, force: bool = False):
        if not self.cache_path or (not self._dirty and not force):
            return
        try:
            folder = os.path.dirname(os.path.abspath(self.cache_path))
            os.makedirs(folder, exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(dict(self._cache), f, ensure_ascii=False)
            os.replace(tmp, self.cache_path)
            self._dirty = False
            self._last_save = time.time()
        except OSError:
            pass

    # -------------------------------------------------------------- providers
    def _bing(self, text: str, src: str, tgt: str):
        """Bing 网页版翻译：抓页面里的 IG / token / key，再调 ttranslatev3。"""
        to = BING_TARGETS.get(tgt)
        if not to:
            raise ProviderError(f"不支持目标语言 {tgt}")
        s = self.session
        now = time.time()
        st = self._bing_state
        if not st or st["exp"] < now:
            r = s.get("https://www.bing.com/translator",
                      headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
                      timeout=self.timeout)
            r.raise_for_status()
            html = r.text
            ig = re.search(r'IG:"([^"]+)"', html)
            key = re.search(r'params_AbusePreventionHelper\s*=\s*\[(\d+),"([^"]+)",(\d+)', html)
            iids = re.findall(r'data-iid="([^"]+)"', html)
            if not (ig and key) or not iids:
                raise ProviderError("解析 Bing 翻译页面参数失败")
            iid = next((x for x in iids if x.startswith("translator.")), iids[0])
            host = urlsplit(r.url).netloc or "www.bing.com"
            st = {"ig": ig.group(1), "iid": iid + ".1", "key": key.group(1),
                  "token": key.group(2), "host": host, "url": r.url,
                  "exp": now + 600}
            self._bing_state = st
        r = s.post(
            f"https://{st['host']}/ttranslatev3",
            params={"isVertical": "1", "IG": st["ig"], "IID": st["iid"]},
            data={
                "fromLang": "auto-detect" if not src or src == "auto" else src,
                "text": text, "to": to, "token": st["token"], "key": st["key"],
                "tryFetchingGenderDebloating": "true",
            },
            headers={"User-Agent": UA, "Referer": st["url"], "Origin": f"https://{st['host']}",
                     "Accept": "*/*"},
            timeout=self.timeout,
        )
        if r.status_code in (401, 403, 429):
            self._bing_state = None
            raise ProviderError(f"HTTP {r.status_code}（可能被反爬拦截）")
        r.raise_for_status()
        data = r.json()
        item = data[0]
        out = "".join(t.get("text", "") for t in item.get("translations", []))
        detected = (item.get("detectedLanguage") or {}).get("language")
        return out, detected

    def _tencent(self, text: str, src: str, tgt: str):
        """腾讯 TranSmart 交互翻译（transmart.qq.com）。"""
        to = TENCENT_TARGETS.get(tgt)
        if not to:
            raise ProviderError(f"不支持目标语言 {tgt}")
        body = {
            "header": {
                "fn": "auto_translation", "session": "",
                "client_key": "browser-chrome-110.0.0-Windows_10-JS_sESG4S4PdnR5PcIsL3",
            },
            "type": "plain", "model_category": "normal", "text_domain": "general",
            "source": {"lang": "auto" if not src or src == "auto" else src, "text_list": [text]},
            "target": {"lang": to},
        }
        r = self.session.post(
            "https://transmart.qq.com/api/imt", json=body,
            headers={"User-Agent": UA, "Origin": "https://transmart.qq.com",
                     "Referer": "https://transmart.qq.com/zh-CN/index"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        j = r.json()
        code = (j.get("header") or {}).get("ret_code")
        if code != "succ":
            raise ProviderError(f"ret_code={code}")
        out = "".join(j.get("auto_translation") or [])
        return out, (j.get("header") or {}).get("lang")

    def _mymemory_chunk(self, chunk: str, s: str, tt: str) -> str:
        r = self.session.get(
            "https://api.mymemory.translated.net/get",
            params={"q": chunk, "langpair": f"{s}|{tt}"},
            headers={"User-Agent": UA},
            timeout=self.timeout,
        )
        r.raise_for_status()
        j = r.json()
        out = (j.get("responseData") or {}).get("translatedText") or ""
        if j.get("responseStatus") != 200 or not out or "MYMEMORY WARNING" in out.upper():
            raise ProviderError(f"status={j.get('responseStatus')}")
        return out

    def _mymemory(self, text: str, src: str, tgt: str):
        s = src if src and src != "auto" else guess_lang(text)
        if s == "zh":
            s = "zh-CN"
        if s == "auto":
            s = "en"
        tt = MYMEMORY_TARGETS.get(tgt, tgt)
        chunks = _split_chunks(text)
        if len(chunks) <= 1:
            return self._mymemory_chunk(text, s, tt), s
        # 长文本切成多段后并发请求，再按原顺序拼接
        ex = ThreadPoolExecutor(max_workers=min(4, len(chunks)), thread_name_prefix="mymemory")
        try:
            futs = [ex.submit(self._mymemory_chunk, c, s, tt) for c in chunks]
            parts = [f.result() for f in futs]
        finally:
            ex.shutdown(wait=False)
        return " ".join(parts), s

    def _google(self, text: str, src: str, tgt: str):
        tl = GOOGLE_TARGETS.get(tgt, tgt)
        sl = "auto" if not src or src == "auto" else GOOGLE_TARGETS.get(src, src)
        r = self.session.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": sl, "tl": tl, "dt": "t", "q": text},
            headers={"User-Agent": UA},
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        out = "".join(seg[0] for seg in data[0] if seg and seg[0])
        detected = data[2] if len(data) > 2 and isinstance(data[2], str) else None
        return out, detected

    def _libre(self, text: str, src: str, tgt: str):
        if not self.libre_urls:
            raise ProviderError("未配置 libre_urls")
        last_err: Exception | None = None
        for base in self.libre_urls:
            try:
                payload = {"q": text, "source": "auto" if not src or src == "auto" else src,
                           "target": LIBRE_TARGETS.get(tgt, tgt), "format": "text"}
                if self.libre_api_key:
                    payload["api_key"] = self.libre_api_key
                r = self.session.post(base.rstrip("/") + "/translate", json=payload,
                                      headers={"User-Agent": UA}, timeout=self.timeout)
                r.raise_for_status()
                j = r.json()
                out = (j.get("translatedText") or "").strip()
                if not out:
                    raise ProviderError("返回为空")
                return out, (j.get("detectedLanguage") or {}).get("language")
            except Exception as e:  # noqa: BLE001
                last_err = e
        raise ProviderError(str(last_err) or "全部实例失败")

    def _openai(self, text: str, src: str, tgt: str):
        """AI 翻译：按句切块（最多 2 路并发）；限流/超时自动退避重试；智谱主模型不可用时降级到 glm-4-flash。"""
        chunks = _split_chunks(text, 600)
        fixed = []
        for c in chunks:
            while len(c) > 760:          # 无标点的超长句再硬切，防止单块过大
                fixed.append(c[:720])
                c = c[720:]
            if c:
                fixed.append(c)
        chunks = fixed or [text]
        errors = []
        for model in self._openai_models():
            try:
                return self._openai_chunks(chunks, src, tgt, model)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{model}: {e}")
        raise ProviderError("；".join(errors) or "AI 翻译失败")

    def _openai_models(self) -> list[str]:
        """模型候选：优先配置的模型；智谱接口下再挂一个 glm-4-flash 兜底（更稳、更少限流）。"""
        cfg = self.openai_config
        base = (cfg.get("base_url") or "").rstrip("/")
        model = (cfg.get("model") or "").strip()
        models = [model] if model else []
        if "bigmodel.cn" in base or "z.ai" in base or model.lower().startswith("glm"):
            if "glm-4-flash" not in models:
                models.append("glm-4-flash")
        return models

    def _openai_chunks(self, chunks: list[str], src: str, tgt: str, model: str):
        if len(chunks) <= 1:
            out = self._openai_retry(chunks[0], src, tgt, model)[0] or ""
            return out.strip(), None
        # 最多 2 路并发：实测 4 路并发会被智谱免费档直接 429
        ex = ThreadPoolExecutor(max_workers=min(2, len(chunks)), thread_name_prefix="ai-chunk")
        try:
            futs = [ex.submit(self._openai_retry, c, src, tgt, model) for c in chunks]
            parts = [(f.result()[0] or "").strip() for f in futs]
            return "\n".join(p for p in parts if p), None
        finally:
            ex.shutdown(wait=False)

    def _openai_retry(self, chunk: str, src: str, tgt: str, model: str):
        """单块请求重试：429 限流退避重试最多 3 次；超时/连接抖动重试 1 次；401 等硬错误不重试。"""
        last: Exception | None = None
        busy = 0
        timed = 0
        for _ in range(5):
            try:
                return self._openai_once(chunk, src, tgt, model)
            except Exception as e:  # noqa: BLE001
                last = e
                msg = f"{type(e).__name__}: {e}".lower()
                if "429" in msg or "1302" in msg or "rate" in msg:
                    busy += 1
                    if busy > 3:
                        break
                    time.sleep(1.0 * busy)          # 1s → 2s → 3s
                elif "timeout" in msg or "timed out" in msg or "connection" in msg:
                    timed += 1
                    if timed > 1:
                        break
                    time.sleep(0.5)
                else:
                    break
        raise ProviderError(str(last))

    def _openai_once(self, text: str, src: str, tgt: str, model: str | None = None):
        cfg = self.openai_config
        base = (cfg.get("base_url") or "").rstrip("/")
        model = (model or cfg.get("model") or "").strip()
        if not base or not model:
            raise ProviderError("未配置 openai 接口")
        lang = LANG_NAMES.get(tgt, tgt)
        sys_prompt = (
            f"You are a translation engine. Translate the user's text into {lang}. "
            "Keep the tone natural and concise (it is a game/software subtitle). "
            "Output ONLY the translation, no explanation, no quotes."
        )
        headers = {"Content-Type": "application/json"}
        if cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        # 长文本生成耗时更长，按长度放宽超时（短句仍用原超时，保证字幕节奏）
        req_timeout = max(self.timeout + 2.0, min(30.0, 8.0 + len(text) * 0.03))
        payload = {"model": model, "temperature": 0.2, "stream": False,
                   "messages": [{"role": "system", "content": sys_prompt},
                                {"role": "user", "content": text}]}
        # 智谱 GLM 部分模型默认带“思考”，会多花好几秒；翻译不需要思考，明确关掉
        low = model.lower()
        if low.startswith("glm") or "bigmodel.cn" in base or "z.ai" in base:
            payload["thinking"] = {"type": "disabled"}
        r = self.session.post(base + "/chat/completions", json=payload,
                              headers=headers, timeout=req_timeout)
        if r.status_code >= 400:
            msg = r.text[:160]
            try:
                j = r.json()
                err = j.get("error") if isinstance(j, dict) else None
                if isinstance(err, dict):
                    code = str(err.get("code", ""))
                    msg = str(err.get("message", ""))
                    if code and code != str(r.status_code):
                        msg = f"{code} {msg}".strip()
                elif isinstance(err, str):
                    msg = err
            except Exception:
                pass
            raise ProviderError(f"HTTP {r.status_code} {msg}")
        j = r.json()
        out = (j.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
        return out.strip('"“”'), None

    # -------------------------------------------------------------- translate
    def healthy_order(self) -> list[str]:
        """当前可尝试的顺序：上次成功的源优先，冷却中的源挪到最后。"""
        now = time.time()
        ready = [p for p in self.providers if self._cooldown.get(p, 0) <= now and p != self._preferred]
        cooling = [p for p in self.providers if self._cooldown.get(p, 0) > now]
        pref = [self._preferred] if self._preferred and self._preferred in self.providers else []
        return pref + ready + cooling

    def translate(self, text: str, src: str | None = None, tgt: str | None = None) -> Translation:
        text = _clean(text)
        src = (src or "auto").strip()
        tgt = tgt or self.default_target
        if not text:
            return Translation("", "none")

        key = self._key(text, src, tgt)
        hit = self._cache.get(key)
        if hit:
            self._cache.move_to_end(key)
            return Translation(hit["t"], hit.get("p", ""), hit.get("d"), cached=True)

        errors: list[str] = []
        try:
            if not self.race:
                return self._translate_sequential(text, src, tgt, key, errors)
            if "openai" in self.providers and self._cooldown.get("openai", 0) <= time.time():
                return self._translate_ai_first(text, src, tgt, key, errors)
            return self._translate_race(text, src, tgt, key, errors)
        finally:
            self.last_errors = errors

    # AI 优先：先单独请求 openai；若 ai_wait 秒内没回来，再并发启动普通源一起竞速
    def _translate_ai_first(self, text, src, tgt, key, errors):
        ex = ThreadPoolExecutor(max_workers=max(2, len(self.providers)), thread_name_prefix="translate")
        futs: dict = {}
        launched = {"ok": False}

        def launch_fallback():
            """启动普通源兜底（只做一次），已请求的 AI 继续跑，谁先成功用谁。"""
            if launched["ok"]:
                return []
            launched["ok"] = True
            now = time.time()
            new_futs = {}
            for p in self.providers:
                if p == "openai" or self._cooldown.get(p, 0) > now:
                    continue
                f = ex.submit(self._call_provider, p, text, src, tgt)
                futs[f] = p
                new_futs[f] = p
            return list(new_futs)

        ai_fut = ex.submit(self._call_provider, "openai", text, src, tgt)
        futs[ai_fut] = "openai"
        try:
            done, pending = wait(list(futs), timeout=self.ai_wait, return_when=FIRST_COMPLETED)
            pending = set(pending)
            for fut in done:
                name = futs[fut]
                try:
                    out, detected = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{name}: {type(e).__name__}: {e}")
                    self._cool_down(name, e)
                    continue
                self._cooldown.pop(name, None)
                return self._accept(name, out, detected, key, errors)
            # AI 没在 ai_wait 内给出结果（或直接失败）→ 拉起普通源兜底
            pending.update(launch_fallback())
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for fut in done:
                    name = futs[fut]
                    try:
                        out, detected = fut.result()
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{name}: {type(e).__name__}: {e}")
                        self._cool_down(name, e)
                        continue
                    self._cooldown.pop(name, None)
                    return self._accept(name, out, detected, key, errors)
        finally:
            ex.shutdown(wait=False)
        raise TranslationError("；".join(errors) or "没有可用的翻译源")

    def _cool_down(self, name: str, err: Exception):
        """按失败类型分档冷却：限流/超时多为短暂抖动，冷却几秒即可（避免抖动一次就禁用几分钟）；
        认证失败、配额用尽等持续性问题才冷却完整时长。"""
        wait = self.cooldown_seconds
        msg = f"{type(err).__name__}: {err}".lower()
        if "429" in msg or "1302" in msg or "rate limit" in msg or "too many requests" in msg:
            wait = min(wait, 6.0)
        elif "timeout" in msg or "timed out" in msg or "connection" in msg:
            wait = min(wait, 15.0)
        elif any(code in msg for code in ("http 500", "http 502", "http 503", "http 504")):
            wait = min(wait, 20.0)
        self._cooldown[name] = time.time() + wait

    def reset_cooldown(self):
        """用户主动点击识别/重试时调用：清空冷却，让每个源都立刻重新尝试（否则一次失败后要干等几分钟）。"""
        self._cooldown.clear()

    # 顺序兜底（race=False 时使用）
    def _translate_sequential(self, text, src, tgt, key, errors):
        for name in self.providers:
            if time.time() < self._cooldown.get(name, 0):
                errors.append(f"{name}: 冷却中")
                continue
            try:
                out, detected = self._call_provider(name, text, src, tgt)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {type(e).__name__}: {e}")
                self._cool_down(name, e)
                continue
            return self._accept(name, out, detected, key, errors)
        raise TranslationError("；".join(errors) or "没有可用的翻译源")

    # 并发竞速：所有未冷却的源同时请求，谁先给出有效译文就用谁
    def _translate_race(self, text, src, tgt, key, errors):
        now = time.time()
        cand = [p for p in self.providers if self._cooldown.get(p, 0) <= now]
        if not cand:
            # 全部在冷却：退化到按顺序试一轮，别让用户干等
            return self._translate_sequential(text, src, tgt, key, errors)
        if len(cand) == 1:
            name = cand[0]
            try:
                out, detected = self._call_provider(name, text, src, tgt)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{name}: {type(e).__name__}: {e}")
                self._cool_down(name, e)
                raise TranslationError("；".join(errors))
            return self._accept(name, out, detected, key, errors)

        ex = ThreadPoolExecutor(max_workers=len(cand), thread_name_prefix="translate")
        futs = {ex.submit(self._call_provider, name, text, src, tgt): name for name in cand}
        try:
            for fut in as_completed(futs):
                name = futs[fut]
                try:
                    out, detected = fut.result()
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{name}: {type(e).__name__}: {e}")
                    self._cool_down(name, e)
                    continue
                self._cooldown.pop(name, None)
                return self._accept(name, out, detected, key, errors)
        finally:
            ex.shutdown(wait=False)
        raise TranslationError("；".join(errors) or "没有可用的翻译源")

    def _call_provider(self, name: str, text: str, src: str, tgt: str):
        fn = getattr(self, "_" + name)
        out, detected = fn(text, src, tgt)
        out = (out or "").strip()
        if not out:
            raise ProviderError("返回为空")
        return out, detected

    def _accept(self, name: str, out: str, detected, key: str, errors: list[str]):
        if name != "openai":  # openai 通常较慢，成功也不必置顶
            self._preferred = name
        self._cache_put(key, {"t": out, "p": name, "d": detected or ""})
        return Translation(out, name, detected)

    def status(self) -> dict:
        """给 UI / 自测用：各源是否在冷却。"""
        now = time.time()
        return {p: (0 if self._cooldown.get(p, 0) <= now else int(self._cooldown[p] - now))
                for p in self.providers}


def _selftest():
    print("== 翻译源连通性自测 ==")
    tr = Translator(timeout=5)
    sample = "Hello, adventurer! The gate is locked from the inside."
    for name in tr.providers:
        t0 = time.time()
        try:
            out, det = getattr(tr, "_" + name)(sample, "auto", "zh-CN")
            print(f"[OK]   {name:8s} {time.time() - t0:.2f}s  {det}  -> {out}")
        except Exception as e:  # noqa: BLE001
            print(f"[FAIL] {name:8s} {time.time() - t0:.2f}s  {type(e).__name__}: {e}")
    print("\n== Translator 兜底链路自测 ==")
    tr = Translator(timeout=3, cache_path="_selftest_cache.json")
    for i in range(3):
        t0 = time.time()
        try:
            res = tr.translate(sample + (" " * i))
            print(f"[OK]   round{i} {time.time() - t0:.2f}s  provider={res.provider} cached={res.cached} -> {res.text}")
        except TranslationError as e:
            print(f"[FAIL] round{i} {time.time() - t0:.2f}s {e}")
    print("cooldown:", tr.status())


if __name__ == "__main__":
    _selftest()
