"""Arma el HTML de una landing a partir de su diseño.

Todo texto que escribe el administrador se escapa; los colores y las imágenes ya vienen validados
(ver schemas_landing.py), así que nada llega crudo a la página.
"""
import html
import json
import random

from app.schemas_landing import LandingDesign

FONT_STACK = "system-ui,-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif"

CHECK_ICON = (
    '<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M5 12.5l4.2 4.2L19 7" '
    'fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def esc(value: str) -> str:
    return html.escape(value, quote=True)


def _rgb(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"{int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)}"


def _title_html(title: str, highlight: str) -> str:
    """Escapa el título y subraya la palabra a resaltar (sin importar mayúsculas)."""
    h = highlight.strip()
    idx = title.lower().find(h.lower()) if h else -1
    if idx < 0:
        return esc(title)
    return f'{esc(title[:idx])}<span class="hl">{esc(title[idx:idx + len(h)])}</span>{esc(title[idx + len(h):])}'


def _css(d: LandingDesign) -> str:
    kicker = d.kicker_color or d.primary_color
    css = f"""
*,*::before,*::after{{box-sizing:border-box}}
html{{-webkit-text-size-adjust:100%}}
body{{margin:0;min-height:100vh;background:{d.bg_color};color:{d.text_color};font-family:{FONT_STACK};line-height:1.5;
  --tx:{d.text_color};--pr:{d.primary_color};--tx-rgb:{_rgb(d.text_color)};--pr-rgb:{_rgb(d.primary_color)};overflow-x:hidden}}
.bg{{position:fixed;inset:0;z-index:0;background-size:cover;background-position:center;{f"background-image:url('{d.background_url}');" if d.background_url else ""}}}
.shade{{position:fixed;inset:0;z-index:0;background:{d.bg_color};opacity:{d.overlay / 100:.2f}}}
.fx{{position:fixed;inset:0;z-index:0;pointer-events:none;overflow:hidden}}
.wrap{{position:relative;z-index:1;max-width:720px;margin:0 auto;padding:40px 22px 56px;display:flex;flex-direction:column;align-items:{ {"left":"flex-start","center":"center","right":"flex-end"}[d.align] };text-align:{d.align}}}
.wrap>*{{max-width:100%}}
.logo{{height:{round(44 * d.logo_size / 100)}px;max-height:220px;width:auto;margin-bottom:28px;display:block}}
.hero{{width:{d.hero_size}%;max-height:46vh;object-fit:contain;margin:0 0 26px;display:block}}
.kicker{{margin:0 0 12px;font-size:14px;font-weight:700;letter-spacing:.04em;color:{kicker}}}
h1{{margin:0 0 14px;font-size:clamp(30px,7.2vw,50px);line-height:1.08;font-weight:800;letter-spacing:-.02em}}
.hl{{color:var(--pr);background:linear-gradient(var(--pr),var(--pr)) 0 100%/100% 3px no-repeat;padding-bottom:2px}}
.sub{{margin:0 0 28px;font-size:clamp(16px,3.6vw,19px);opacity:.82;max-width:560px}}
.name{{width:min(420px,100%);margin:0 0 12px;padding:15px 18px;border-radius:14px;border:1px solid rgba(var(--tx-rgb),.28);
  background:rgba(var(--tx-rgb),.08);color:var(--tx);font:inherit;font-size:17px;text-align:{d.align}}}
.name::placeholder{{color:rgba(var(--tx-rgb),.55)}}
.name:focus{{outline:3px solid var(--pr);outline-offset:2px}}
.cta{{position:relative;overflow:hidden;width:min(420px,100%);padding:18px 24px;border:0;border-radius:16px;cursor:pointer;
  background:{d.button_color};color:{d.button_text_color};font:inherit;font-size:18px;font-weight:800;
  box-shadow:0 10px 30px rgba(0,0,0,.28);transition:transform .15s ease,filter .15s ease}}
.cta:hover{{transform:translateY(-1px);filter:brightness(1.06)}}
.cta:active{{transform:translateY(1px)}}
.cta:focus-visible{{outline:3px solid var(--tx);outline-offset:3px}}
.cta[disabled]{{opacity:.7;cursor:wait}}
.note{{margin:12px 0 0;font-size:14px;opacity:.7}}
.count{{margin:10px 0 0;font-size:14px;opacity:.85}}
.err{{margin:12px 0 0;font-size:14px;font-weight:600;color:#FCA5A5}}
.badges{{display:flex;flex-wrap:wrap;gap:8px;margin:22px 0 0;padding:0;list-style:none;justify-content:{ {"left":"flex-start","center":"center","right":"flex-end"}[d.align] }}}
.badges li{{padding:7px 14px;border-radius:99px;font-size:14px;font-weight:600;border:1px solid rgba(var(--tx-rgb),.22);background:rgba(var(--tx-rgb),.07)}}
.benefits{{width:100%;margin:36px 0 0;padding:0;list-style:none;display:grid;gap:12px;text-align:left}}
.benefits li{{display:flex;gap:14px;align-items:center;padding:16px 18px;border-radius:16px;font-size:17px;font-weight:600;
  background:rgba(var(--tx-rgb),.06);border:1px solid rgba(var(--tx-rgb),.12)}}
.benefits li svg{{flex:none;color:var(--pr)}}
.glass .benefits li{{backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);box-shadow:inset 0 1px 0 rgba(var(--tx-rgb),.14),0 8px 24px rgba(0,0,0,.18)}}
.glass .benefits li svg{{width:34px;height:34px;padding:6px;border-radius:50%;background:rgba(var(--pr-rgb),.18);box-shadow:0 0 18px rgba(var(--pr-rgb),.35)}}
.trust{{margin:30px 0 0;font-size:15px;opacity:.8;max-width:560px}}
.foot{{margin:44px 0 0;font-size:12.5px;opacity:.6;max-width:560px}}
.toast{{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:5;padding:12px 18px;border-radius:12px;background:#111827;color:#fff;font-size:14px}}
[hidden]{{display:none!important}}
.aurora i{{position:absolute;width:70vmax;height:70vmax;border-radius:50%;filter:blur(70px);opacity:.38}}
.aurora i:nth-child(1){{left:-25vmax;top:-30vmax;background:rgb({_rgb(d.primary_color)})}}
.aurora i:nth-child(2){{right:-30vmax;top:10vmax;background:rgb({_rgb(d.button_color)});opacity:.26}}
.aurora i:nth-child(3){{left:10vmax;bottom:-40vmax;background:rgb({_rgb(d.primary_color)});opacity:.22}}
.stars b{{position:absolute;width:3px;height:3px;border-radius:50%;background:rgb(var(--tx-rgb));opacity:.7}}
"""
    return css


def _motion_css(d: LandingDesign) -> str:
    rules = []
    if d.button_anim == "shine":
        rules.append(
            ".cta::after{content:'';position:absolute;top:0;left:-60%;width:40%;height:100%;"
            "background:linear-gradient(100deg,transparent,rgba(255,255,255,.55),transparent);transform:skewX(-18deg);"
            "animation:shine 3.2s ease-in-out infinite}"
            "@keyframes shine{0%,55%{left:-60%}100%{left:130%}}"
        )
    if d.button_anim == "pulse":
        rules.append(
            f".cta{{animation:pulse 2s ease-out infinite}}"
            f"@keyframes pulse{{0%{{box-shadow:0 0 0 0 rgba({_rgb(d.button_color)},.55),0 10px 30px rgba(0,0,0,.28)}}"
            f"70%,100%{{box-shadow:0 0 0 18px rgba({_rgb(d.button_color)},0),0 10px 30px rgba(0,0,0,.28)}}}}"
        )
    if d.aurora:
        rules.append(
            ".aurora i{animation:drift 18s ease-in-out infinite alternate}"
            ".aurora i:nth-child(2){animation-duration:23s}.aurora i:nth-child(3){animation-duration:27s}"
            "@keyframes drift{from{transform:translate3d(0,0,0) scale(1)}to{transform:translate3d(6vmax,4vmax,0) scale(1.15)}}"
        )
    if d.stars:
        rules.append(".stars b{animation:twinkle 3.4s ease-in-out infinite}"
                     "@keyframes twinkle{0%,100%{opacity:.15}50%{opacity:.9}}")
    if d.float_images:
        rules.append(".hero,.logo{animation:floaty 5s ease-in-out infinite}"
                     "@keyframes floaty{0%,100%{transform:translateY(0)}50%{transform:translateY(-8px)}}")
    if d.fade_in:
        rules.append(".wrap>*{animation:rise .7s cubic-bezier(.2,.7,.2,1) both}"
                     + "".join(f".wrap>*:nth-child({i}){{animation-delay:{(i - 1) * 70}ms}}" for i in range(2, 12))
                     + "@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}")
    if d.float_images and d.fade_in:  # las dos animaciones conviven en la imagen principal y el logo
        rules.append(".hero,.logo{animation:rise .7s cubic-bezier(.2,.7,.2,1) both,floaty 5s ease-in-out infinite}")
    css = "".join(rules)
    if not css or d.force_motion:
        return css
    return f"@media (prefers-reduced-motion:no-preference){{{css}}}"


def _stars() -> str:
    rnd = random.Random(7)  # fijo: la misma página siempre sale igual
    return "".join(
        f'<b style="left:{rnd.randint(2, 98)}%;top:{rnd.randint(2, 98)}%;animation-delay:{rnd.randint(0, 34) / 10}s"></b>'
        for _ in range(34)
    )


def _pixel_snippet(pixel_id: str) -> str:
    return (
        "<script>!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?"
        "n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;n.push=n;n.loaded=!0;"
        "n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;t.src=v;s=b.getElementsByTagName(e)[0];"
        "s.parentNode.insertBefore(t,s)}(window,document,'script','https://connect.facebook.net/en_US/fbevents.js');"
        f"fbq('init','{pixel_id}');fbq('track','PageView');</script>"
    )


# Lo único que corre en la página: registra la visita, y al tocar el botón pide el link de WhatsApp.
PAGE_SCRIPT = """
(function(){
  var cfg=JSON.parse(document.getElementById('cfg').textContent);
  var btn=document.getElementById('cta'),nm=document.getElementById('nm'),err=document.getElementById('err'),cnt=document.getElementById('count');
  var code=null,busy=false;
  function cookie(n){var m=document.cookie.match(new RegExp('(?:^|; )'+n+'=([^;]*)'));return m?decodeURIComponent(m[1]):null}
  function toast(t){var e=document.createElement('div');e.className='toast';e.textContent=t;document.body.appendChild(e);setTimeout(function(){e.remove()},2600)}
  var ready=Promise.resolve(null);
  if(!cfg.preview){
    var p=new URLSearchParams(location.search);
    try{code=sessionStorage.getItem('lp_'+cfg.slug)}catch(e){}
    if(!code){
      ready=new Promise(function(r){setTimeout(r,600)}).then(function(){
        return fetch('/l/'+cfg.slug+'/visit',{method:'POST',headers:{'Content-Type':'application/json'},keepalive:true,body:JSON.stringify({
          fbclid:p.get('fbclid'),fbc:cookie('_fbc'),fbp:cookie('_fbp'),source_url:location.href.split('#')[0],
          utm_source:p.get('utm_source'),utm_medium:p.get('utm_medium'),utm_campaign:p.get('utm_campaign'),utm_content:p.get('utm_content')})});
      }).then(function(r){return r.json()}).then(function(d){code=d.code;try{sessionStorage.setItem('lp_'+cfg.slug,code)}catch(e){}return code}).catch(function(){return null});
    } else {ready=Promise.resolve(code)}
  }
  function go(){
    if(busy)return;
    var name=nm?nm.value.trim():'';
    if(cfg.askName&&!name){nm.focus();return}
    if(cfg.preview){toast('Vista previa: acá se abre WhatsApp');return}
    busy=true;btn.disabled=true;err.hidden=true;
    try{if(window.fbq)window.fbq('track','Contact')}catch(e){}
    Promise.race([ready,new Promise(function(r){setTimeout(r,1500)})]).then(function(){
      return fetch('/l/'+cfg.slug+'/go',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:code,name:name||null})});
    }).then(function(r){if(!r.ok)throw r;return r.json()}).then(function(d){location.href=d.url})
    .catch(function(r){
      busy=false;btn.disabled=false;
      var show=function(m){err.textContent=m;err.hidden=false};
      if(r&&r.json){r.json().then(function(b){show(b.detail||'No pudimos abrir WhatsApp. Probá de nuevo.')}).catch(function(){show('No pudimos abrir WhatsApp. Probá de nuevo.')})}
      else show('No pudimos abrir WhatsApp. Probá de nuevo.');
    });
  }
  btn.addEventListener('click',go);
  if(cfg.auto&&!cfg.askName&&!cfg.preview){
    var left=cfg.seconds;cnt.hidden=false;cnt.querySelector('b').textContent=left;
    var t=setInterval(function(){left--;if(left<=0){clearInterval(t);go()}else cnt.querySelector('b').textContent=left},1000);
    btn.addEventListener('click',function(){clearInterval(t);cnt.hidden=true});
  }
})();
"""


def render_landing(
    *,
    slug: str,
    design: LandingDesign,
    pixel_id: str | None = None,
    auto_redirect: bool = False,
    redirect_seconds: int = 5,
    preview: bool = False,
) -> str:
    d = design
    body_classes = " ".join(c for c, on in (("glass", d.glass_cards),) if on)
    auto = auto_redirect and not d.ask_name

    parts: list[str] = []
    if d.logo_url:
        parts.append(f'<img class="logo" src="{esc(d.logo_url)}" alt="">')
    if d.show_hero and d.hero_url:
        parts.append(f'<img class="hero" src="{esc(d.hero_url)}" alt="">')
    if d.kicker:
        parts.append(f'<p class="kicker">{esc(d.kicker)}</p>')
    parts.append(f"<h1>{_title_html(d.title, d.highlight)}</h1>")
    if d.subtitle:
        parts.append(f'<p class="sub">{esc(d.subtitle)}</p>')
    if d.ask_name:
        parts.append(
            f'<input id="nm" class="name" type="text" maxlength="60" autocomplete="given-name" '
            f'placeholder="{esc(d.ask_name_label)}" aria-label="{esc(d.ask_name_label)}">'
        )
    parts.append(f'<button id="cta" class="cta" type="button">{esc(d.cta_text)}</button>')
    if d.cta_note:
        parts.append(f'<p class="note">{esc(d.cta_note)}</p>')
    parts.append(f'<p id="count" class="count" hidden>Te llevamos a WhatsApp en <b>{redirect_seconds}</b> s…</p>')
    parts.append('<p id="err" class="err" role="alert" hidden></p>')
    if d.badges:
        parts.append('<ul class="badges">' + "".join(f"<li>{esc(b)}</li>" for b in d.badges) + "</ul>")
    if d.show_benefits and d.benefits:
        parts.append('<ul class="benefits">' + "".join(f"<li>{CHECK_ICON}<span>{esc(b)}</span></li>" for b in d.benefits) + "</ul>")
    if d.show_trust and d.trust_text:
        parts.append(f'<p class="trust">{esc(d.trust_text)}</p>')
    if d.show_footer and d.footer:
        parts.append(f'<p class="foot">{esc(d.footer)}</p>')

    fx = ""
    if d.aurora:
        fx += '<div class="fx aurora" aria-hidden="true"><i></i><i></i><i></i></div>'
    if d.stars:
        fx += f'<div class="fx stars" aria-hidden="true">{_stars()}</div>'

    cfg = {"slug": slug, "askName": d.ask_name, "auto": auto, "seconds": redirect_seconds, "preview": preview}
    cfg_json = json.dumps(cfg).replace("<", "\\u003c")
    pixel = _pixel_snippet(pixel_id) if pixel_id and not preview else ""

    return (
        "<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex,nofollow\">"
        f"<title>{esc(d.title)}</title>"
        f"<style>{_css(d)}{_motion_css(d)}</style>{pixel}</head>"
        f"<body class=\"{body_classes}\"><div class=\"bg\"></div><div class=\"shade\"></div>{fx}"
        f"<main class=\"wrap\">{''.join(parts)}</main>"
        f"<script type=\"application/json\" id=\"cfg\">{cfg_json}</script>"
        f"<script>{PAGE_SCRIPT}</script></body></html>"
    )


def unavailable_page() -> str:
    return (
        "<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<meta name=\"robots\" content=\"noindex\"><title>Página no disponible</title>"
        f"<style>body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0F172A;color:#F8FAFC;"
        f"font-family:{FONT_STACK};text-align:center;padding:24px}}p{{opacity:.7}}</style></head>"
        "<body><main><h1>Esta página no está disponible</h1><p>Puede que el link haya cambiado o esté en pausa.</p></main></body></html>"
    )
