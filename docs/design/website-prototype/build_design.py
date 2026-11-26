"""Build the isolated, offline HTML/CSS design. Never imports or calls the app."""
from collections import defaultdict
from html import escape as esc
from pathlib import Path
import json

from plan import PAGES, SHARED, BOUNDARIES

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
BY_KEY = {p["key"]: p for p in PAGES}
BODIES = {}


def build_default_theme():
    """Design-only theme definition. One default; no application settings or runtime."""
    theme=json.loads((ROOT/'themes/default.json').read_text(encoding='utf-8'))
    assert theme['id']=='default' and theme['name']=='Default'
    assert theme['colorScheme']=='dark'
    aliases={'bg':'background','panel':'surface','panel2':'surface-raised','line':'border','text':'foreground','muted':'foreground-muted','accent':'primary','accent-dim':'primary-subtle','green':'success','red':'danger'}
    css=['/* Generated from themes/default.json by the isolated design builder. */',':root,html[data-theme="default"]{','  color-scheme:dark;']
    css.extend(f'  --{key}:{value};' for key,value in theme['tokens'].items())
    css.extend(f'  --{key}:var(--{value});' for key,value in aliases.items())
    css.append('}')
    (DIST/'theme-default.css').write_text('\n'.join(css)+'\n',encoding='utf-8')


def theme_setting():
    miniature='<div class="theme-miniature" aria-hidden="true"><div class="theme-mini-sidebar"><span></span><span></span><span></span><span></span></div><div class="theme-mini-main"><div class="theme-mini-line"></div><div class="theme-mini-hero"><span></span></div><div class="theme-mini-cards"><span></span><span></span><span></span></div></div></div>'
    return '<section class="panel theme-setting" id="appearance"><div class="theme-setting-intro"><div><h2>Appearance</h2><p>Choose how your library looks.</p></div>'+tag('Current theme')+'</div><div class="theme-current">'+miniature+'<div><div class="theme-current-name"><h3>Default</h3>'+tag('Selected','amber')+'</div><p>Charcoal surfaces with warm amber accents.</p><div class="theme-palette" role="img" aria-label="Default palette: charcoal background, dark surfaces, warm amber accent and soft white text"><span class="theme-bg"></span><span class="theme-surface"></span><span class="theme-accent"></span><span class="theme-text"></span></div></div></div></section>'


def icon(name):
    paths = {
        "home": '<path d="m3 10 9-7 9 7v10H15v-7H9v7H3Z"/>',
        "anime": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 8 6 4-6 4Z"/>',
        "film": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 16h4M17 8h4M17 16h4"/>',
        "tv": '<rect x="3" y="7" width="18" height="14" rx="2"/><path d="m8 2 4 5 4-5"/>',
        "heart": '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0l-1 1-1-1a5.5 5.5 0 0 0-7.8 7.8L12 21l8.8-8.6a5.5 5.5 0 0 0 0-7.8Z"/>',
        "download": '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
        "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 11h18M8 15h1M15 15h1"/>',
        "bell": '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
        "device": '<rect x="2" y="3" width="15" height="12" rx="2"/><path d="M9 15v5M5 20h8"/><rect x="17" y="10" width="5" height="11" rx="1"/>',
        "spark": '<path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4ZM20 2v4M18 4h4"/>',
        "settings": '<circle cx="12" cy="12" r="3"/><path d="m9 3-.6 2.3-2 .9-2.1-.6-2 3.4 1.6 1.7v2.6L2.3 15l2 3.4 2.1-.6 2 .9L9 21h4l.6-2.3 2-.9 2.1.6 2-3.4-1.6-1.7v-2.6L19.7 9l-2-3.4-2.1.6-2-.9L13 3Z"/>',
        "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
        "play": '<path d="m8 4 13 8-13 8Z"/>',
        "next": '<path d="m5 5 10 7-10 7ZM19 5v14"/>',
        "chevron": '<path d="m9 5 7 7-7 7"/>',
        "down": '<path d="m6 9 6 6 6-6"/>',
        "volume": '<path d="M11 4 5 9H2v6h3l6 5ZM15 8a6 6 0 0 1 0 8M18 4a11 11 0 0 1 0 16"/>',
        "fullscreen": '<path d="M8 3H3v5M16 3h5v5M21 16v5h-5M8 21H3v-5"/>',
        "pip": '<rect x="2" y="4" width="20" height="16" rx="2"/><rect x="12" y="11" width="7" height="6" rx="1"/>',
        "subtitles": '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M5 11h3M11 11h7M5 15h7M15 15h4"/>',
        "check": '<path d="m4 12 5 5L20 6"/>',
        "plus": '<path d="M12 5v14M5 12h14"/>',
        "pause": '<path d="M8 4v16M16 4v16"/>',
        "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
        "shield": '<path d="m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6Z"/><path d="m8 12 3 3 5-6"/>',
        "folder": '<path d="M3 5h6l2 3h10v12H3Z"/>',
        "link": '<path d="m9 15 6-6M8 16l-1 1a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0M16 8l1-1a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0"/>',
        "filter": '<path d="M3 5h18M7 12h10M10 19h4"/>',
        "grid": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
        "menu": '<path d="M3 5h18M3 12h18M3 19h18"/>',
        "close": '<path d="m6 6 12 12M6 18 18 6"/>',
        "refresh": '<path d="M20 9a8 8 0 1 0 0 7M20 3v6h-6"/>',
    }
    return f'<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{paths.get(name, paths["info"])}</svg>'


def url(key):
    return BY_KEY[key]["file"] if key in BY_KEY else key


def link(key, text, cls="", ico=None):
    return f'<a href="{esc(url(key), quote=True)}" class="{cls}">{icon(ico) if ico else ""}{text}</a>'


def btn(text, key="#preview", primary=False, ico=None, cls=""):
    return link(key, text, f'btn {"primary" if primary else ""} {cls}', ico)


def tag(text, color=""):
    return f'<span class="tag {color}">{text}</span>'


def heading(title, subtitle="", action=""):
    return f'<header class="page-heading"><div><h1>{title}</h1><p>{subtitle}</p></div>{action}</header>'


def panel(title, body, cls=""):
    return f'<section class="panel {cls}"><h2>{title}</h2>{body}</section>'


def callout(text, kind=""):
    return f'<div class="callout {kind}">{icon("info")}<div>{text}</div></div>'


def section(title, body, more="", target="#preview"):
    return f'<section class="section"><div class="section-head"><h2>{title}</h2>{link(target, more) if more else ""}</div>{body}</section>'


def field(label, value="", kind="text", hint="", options=None, disabled=False):
    dis = " disabled" if disabled else ""
    if options:
        control = f'<select{dis}>' + "".join(f'<option>{esc(o)}</option>' for o in options) + '</select>'
    elif kind == "textarea":
        control = f'<textarea{dis} placeholder="{esc(value, quote=True)}"></textarea>'
    else:
        control = f'<input type="{kind}" value="{esc(value, quote=True)}"{dis} autocomplete="off">'
    return f'<label class="field"><span>{label}</span>{control}<small>{hint}</small></label>'


def select(label, options, cls=""):
    return f'<label class="{cls}"><span class="sr-only">{label}</span><select>' + ''.join(f'<option>{esc(o)}</option>' for o in options) + '</select></label>'


def check(label, hint="", checked=False, radio=False, name=""):
    control = f'<input type="{"radio" if radio else "checkbox"}" {"checked" if checked else ""} {f"name={name}" if name else ""}>'
    return f'<label class="check-row">{control}<span>{label}<small>{hint}</small></span></label>'


def switch(label, hint="", on=False):
    return f'<label class="setting-row"><span><strong>{label}</strong><p>{hint}</p></span><input class="switch" type="checkbox" {"checked" if on else ""} aria-label="{esc(label, quote=True)}"></label>'


def actions(primary="Review changes", cancel="settings"):
    return f'<div class="actions">{btn("Cancel", cancel, cls="ghost")}{btn(primary,"#review",True)}</div>'


def kv(rows):
    return '<dl class="key-values">' + ''.join(f'<div><dt>{a}</dt><dd>{b}</dd></div>' for a,b in rows) + '</dl>'


def table(headers, rows, caption=""):
    return '<div class="table-wrap"><table>' + (f'<caption>{caption}</caption>' if caption else '') + '<thead><tr>' + ''.join(f'<th scope="col">{h}</th>' for h in headers) + '</tr></thead><tbody>' + ''.join('<tr>'+''.join(f'<td>{v}</td>' for v in row)+'</tr>' for row in rows) + '</tbody></table></div>'


def tabs(items, active=0):
    return '<nav class="tabs" aria-label="View options">'+''.join(f'<a href="{url(key)}" class="{"active" if i==active else ""}" {"aria-current=page" if i==active else ""}>{label}</a>' for i,(label,key) in enumerate(items))+'</nav>'


def progress(value=62):
    return f'<div class="progress" role="img" aria-label="{value}% complete"><span style="width:{value}%"></span></div>'


def stat(label, value, hint):
    return f'<div class="stat"><span>{label}</span><strong>{value}</strong><span>{hint}</span></div>'


def empty(title, text, action="Browse anime", target="anime", ico="folder"):
    return f'<div class="empty">{icon(ico)}<h3>{title}</h3><p>{text}</p>{btn(action,target)}</div>'


TITLES = [
    ("Summer in Orbit",0,"2026 · Sci-fi, Slice of life","1 / 12 episodes","anime-detail"),
    ("Beyond the Blue",1,"2025 · Adventure, Drama","8 / 12 episodes","anime-detail"),
    ("Paper Lanterns",2,"2026 · Fantasy, Romance","3 / 12 episodes","anime-detail"),
    ("The Quiet Forest",3,"2024 · Fantasy, Mystery","12 / 12 episodes","anime-detail"),
    ("Harbour Light",4,"2025 · Sci-fi · 1h 48m","Local movie","movie-detail"),
    ("After the Rain",5,"2026 · Crime, Drama","4 / 8 episodes","tv-detail"),
]


def poster(index, extra=None, state='downloaded'):
    title, art, meta, available, target = TITLES[index % len(TITLES)]
    if extra:
        title, meta, available = extra
    label = "Original audio" if index==5 else "Russian DUB"
    badge=f'<span class="tag availability-badge {state}">{"Downloaded" if state=="downloaded" else "Watched"}</span>' if state in ['downloaded','watched'] else ''
    if state!='downloaded': target='anime-detail-watched.html' if state=='watched' else 'anime-detail-unavailable.html'
    local_text='1080p · Local' if state=='downloaded' else ('No local files' if state=='watched' else 'Not downloaded')
    return f'<article class="poster-card" data-availability="{state}"><a href="{url(target)}" aria-label="Open {esc(title, quote=True)}"><div class="poster art-{art}" role="img" aria-label="{esc(title, quote=True)} artwork">{badge}<div class="poster-bottom">{available}<br><span>{label}</span></div></div><h3>{title}</h3></a><p>{meta}</p><div class="card-meta"><span>{local_text}</span><a href="watchlist.html" aria-label="Add {esc(title, quote=True)} to watchlist">+</a></div></article>'


def posters(indices=(0,1,2,3)):
    return '<div class="poster-grid compact">'+''.join(poster(i) for i in indices)+'</div>'


def pagination(count="12 titles"):
    return f'<div class="pagination"><span>{count} · Sample catalogue</span><div class="row">{btn("Previous","#preview",cls="small-btn ghost")}{btn("1","#main",cls="small-btn selected")}{btn("2","#preview",cls="small-btn ghost")}{btn("Next","#preview",cls="small-btn ghost")}</div></div>'


NAV = [("home","Home","home"),("anime","Anime","anime"),("movies","Movies","film"),("tv","TV shows","tv"),("watchlist","Watchlist","heart"),("downloads","Downloads","download"),("calendar","Calendar","calendar"),("notifications","Notifications","bell"),("history","History","clock"),("devices","Devices","device"),("assistant","Assistant","spark")]


def nav_html(active):
    family={"anime-detail":"anime","movie-detail":"movies","tv-detail":"tv","download-review":"downloads","batch":"downloads","transfer":"downloads","watch-detail":"watchlist","source-preview":"anime"}
    active=family.get(active,active)
    result=''
    for i,(key,label,ico) in enumerate(NAV):
        if i==6: result+='<div class="nav-label">Your space</div>'
        result+=f'<a class="nav-link {"active" if key==active else ""}" href="{url(key)}" {"aria-current=page" if key==active else ""}>{icon(ico)}{label}{"<span class=count>3</span>" if key=="downloads" else ""}</a>'
    return result


def modal(mid, title, body, buttons=None, wide=False):
    return f'<section class="modal" id="{mid}" role="dialog" aria-labelledby="{mid}-title"><div class="modal-box {"wide" if wide else ""}"><a class="close" href="#main" aria-label="Close dialog">{icon("close")}</a><span class="eyebrow">Design preview</span><h2 id="{mid}-title">{title}</h2>{body}<div class="actions">{buttons or btn("Back to page", "#main", True)}</div></div></section>'


def all_modals(p):
    review = callout('This is a sample review. No settings will be saved and no transfer will start.') + '<div class="review-line"><span>Scope</span><strong>'+p['title']+'</strong></div><div class="review-line"><span>Profile</span><strong>Tom · Personal</strong></div><div class="review-line"><span>Effect</span><strong>Only the explicitly reviewed change</strong></div><div class="review-line"><span>Freshness</span><strong>Recheck before confirmation</strong></div><p class="space-top">The implemented screen will show authoritative current and proposed values, dependencies and the expiry of a single-use confirmation.</p>'
    settings = field('Audio track',options=['Russian · Example Studio','Japanese · Original']) + field('Subtitles',options=['Off','English · Reviewed local track']) + field('Quality',options=['1080p · Original file']) + switch('Autoplay next available episode','An unavailable episode stops playback; it never starts a download.') + '<p>Original playback is the default. Unsupported formats require a clear explanation and an explicit compatible option.</p>'
    if p['key']=='tv-detail': settings=settings.replace('Russian · Example Studio','English · Original').replace('<option>Japanese · Original</option>','')
    return ''.join([
        modal('preview','Static design only','<p>This control illustrates the intended interface. Playback, filtering, account actions and saved changes are not connected to the application.</p><p>You can navigate the linked pages and open native menus to inspect the design.</p>',btn('View all screen states','states')+btn('Return','#main',True)),
        modal('review','Review before confirming',review,btn('Cancel','#main')+btn('Confirm · design only','#preview',True)),
        modal('cancel-review','Cancel this request?', '<p>This design keeps the library file and the transfer history. A shared transfer is not cancelled by cancelling a batch receipt.</p>'+callout('Later episodes remain held when a predecessor is paused, failed or cancelled. Continuing past it requires an explicit skip.'),btn('Keep request','#main')+btn('Confirm · design only','#preview',cls='danger-btn')),
        modal('unavailable','Episode 2 is not ready', '<p>Summer in Orbit · S1 E2 · Russian DUB</p>'+kv([('Status',tag('Downloading · 62%','amber')),('Next step','Verify and import'),('Later episodes','Waiting in order')])+'<p class="space-top">Playback will become available after verified import. Choosing Next does not queue a download.</p>',btn('Back to player','#player')+btn('View download','transfer',True)),
        modal('player-settings','Audio, subtitles & playback',settings),
        modal('expanded-player','Expanded player layout', '<div class="player"><div class="player-center">'+btn('Play preview','#preview',ico='play')+'<small>Layout only · no video attached</small></div></div>',wide=True),
    ])


def spec(p):
    return f'<details class="specification"><summary><span>Page specification · {len(p["elements"])} element groups</span><span>Design review only +</span></summary><p class="space-top">{p["purpose"]}</p><ul>'+''.join(f'<li>{esc(e)}</li>' for e in p['elements'])+'</ul><p><strong>States:</strong> '+esc(' · '.join(p['states']))+'</p><p><strong>Access:</strong> '+esc(p['access'])+' · <strong>Readiness:</strong> '+esc(p['readiness'])+'</p><p>'+esc(p['dialogs'])+'</p>'+link('design-plan.html#'+p['key'],'Open full design plan','inline-link')+'</details>'


def shell(p, body, auth=False):
    key=p['key']; admin=p['group']=='Administration'
    side=f'<aside class="sidebar"><a class="brand" href="index.html"><span class="brand-mark">{icon("play")}</span>Mediahouse</a><nav aria-label="Main navigation">{nav_html(key)}</nav><div class="sidebar-bottom">{link("settings","Settings","nav-link active" if key=="settings" or admin else "nav-link","settings")}{link("help","Help & shortcuts","nav-link","info")}<div class="server-mini"><span class="dot"></span>Local server · sample<br><span class="version">Website concept / 01</span></div></div></aside>'
    mobile=f'<details class="mobile-nav"><summary aria-label="Open navigation">{icon("menu")}</summary><nav class="mobile-menu" aria-label="Mobile navigation">{nav_html(key)}{link("settings","Settings","nav-link","settings")}{link("help","Help","nav-link","info")}</nav></details>'
    top=f'<header class="topbar">{mobile}{link("search",icon("search")+"Search your library…<kbd>Search</kbd>","global-search")}<div class="top-actions">{link("notifications",icon("bell")+"<span class=sr-only>Notifications</span>")}{link("profiles","<span class=avatar>T</span><span>Tom</span>"+icon("down"),"profile-link")}</div></header>'
    ribbon='<div class="prototype-bar"><span>DESIGN PREVIEW · SAMPLE DATA · NO SERVER CONNECTION</span><a href="design-plan.html">Design map</a></div>'
    crumb=f'<div class="breadcrumbs">{link("settings","Settings")}<span>/</span><span>{p["title"]}</span>{tag("Administrator","amber")}</div>' if admin else ''
    foot='<footer class="page-footer"><span>Fictional catalogue · Controls illustrate the design; nothing is saved or downloaded.</span><span><a href="design-plan.html">Page & element inventory</a> · <a href="states.html">UI states</a> · <a href="login.html">Sign-in screen</a></span></footer>'
    inner=(body if auth else crumb+body)+spec(p)+foot
    if auth: layout=f'<main id="main" class="content" style="padding-top:50px">{inner}</main>'
    else: layout=side+f'<div class="shell">{top}<main id="main" class="content">{inner}</main></div>'
    return '<!doctype html><html lang="en" data-theme="default"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow"><meta name="description" content="Local static website design for a private household media library."><title>'+esc(p['title'])+' · Mediahouse design</title><link rel="stylesheet" href="styles.css"><link rel="stylesheet" href="theme-default.css"><link rel="stylesheet" href="theme-components.css"></head><body><a class="skip" href="#main">Skip to content</a>'+ribbon+layout+all_modals(p)+'</body></html>'


def settings_nav(active):
    items=[('settings','Overview'),('profile-settings','Profile & playback'),('audio-quality','DUB & quality'),('notification-settings','Notifications'),('account-settings','Account & security')]
    return '<nav class="settings-subnav" aria-label="Settings">'+''.join(link(k,t,'active' if active==k else '') for k,t in items)+'</nav>'


def toolbar(kind='anime'):
    more=field('Year',options=['All years','2026','2025','2024'])+field('Season',options=['Any season','Winter','Spring','Summer','Autumn'])+field('Format',options=['All formats','TV series','Film','Special'])+field('DUB group',options=['Any available group','Example Studio'])+field('Quality',options=['Any resolution','2160p','1080p','720p'])+btn('Apply · design only','#preview',True)
    return '<div class="toolbar"><label class="input-wrap grow"><span class="sr-only">Search titles</span>'+icon('search')+'<input placeholder="Search titles…" type="search"></label>'+select('Genre',['All genres','Adventure','Drama','Fantasy','Sci-fi'])+select('Audio',['All audio','Russian DUB','Original audio'])+select('Status',['All statuses','In progress','Complete','Not started'])+f'<details class="filters"><summary class="btn ghost">{icon("filter")}More filters</summary><div class="popover">{more}</div></details>'+select('Sort',['Recently added','Title A–Z','Release year'])+btn('<span class=sr-only>Grid</span>','#main',ico='grid',cls='icon-only')+btn('<span class=sr-only>List</span>','#preview',ico='menu',cls='icon-only')+'</div>'


def player(kind='anime'):
    if kind=='movie': selection=select('Version',['Theatrical · 1h 48m'])
    else: selection=select('Season',['Season 1','Season 2 · unavailable'])+select('Episode',['Episode 1 · Local','Episode 2 · Downloading','Episode 3 · Waiting','Episode 4 · Waiting','Episode 5 · Not downloaded'])+btn('Next','#unavailable',ico='next',cls='small-btn')
    if kind=='tv': selection=select('Season',['Season 1'])+select('Episode',['Episode 1 · Local','Episode 2 · Local','Episode 3 · Local','Episode 4 · Local','Episode 5 · Not downloaded'])+btn('Next','#preview',ico='next',cls='small-btn')
    title='Harbour Light' if kind=='movie' else ('After the Rain' if kind=='tv' else 'Summer in Orbit')
    audio=select('Audio version',['English · Original'] if kind=='tv' else ['Russian DUB · Example Studio','Japanese · Original'], 'audio-select')
    controls=link('#preview',icon('play')+'<span class="sr-only">Play or pause</span>')+'<span class="time">00:00</span><a href="#preview" class="seek" aria-label="Seek through video"><span></span></a><span class="time">24:10</span>'+link('#player-settings',icon('volume')+'<span class=sr-only>Volume</span>')+link('#player-settings',icon('subtitles')+'<span class=sr-only>Subtitles</span>','optional')+link('#player-settings','1080p · Original','quality')+link('#player-settings',icon('settings')+'<span class=sr-only>Player settings</span>')+link('#preview',icon('pip')+'<span class=sr-only>Picture in picture</span>','optional')+link('#expanded-player',icon('fullscreen')+'<span class=sr-only>Expand player preview</span>')
    if kind=='movie': controls=controls.replace('24:10','1:48:00')
    return '<section class="player-section" aria-label="Embedded player"><div class="player-toolbar">'+selection+audio+'</div><div class="player '+kind+'" id="player"><div class="player-caption">'+title+' · '+('Theatrical version' if kind=='movie' else 'Episode 1 — The first signal')+'</div><div class="player-center">'+btn('<span class="sr-only">Play video preview</span>','#preview',ico='play')+'<small>Player design · no video attached</small></div><div class="player-controls">'+controls+'</div></div><div class="player-foot"><span>'+icon('check')+' Local file · '+('1h 48m' if kind=='movie' else '24m 10s')+' · Original quality</span>'+btn('Manage downloads','download-review' if kind=='anime' else 'providers',ico='download',cls='ghost')+'</div></section>'


def continue_cards():
    cards=[]
    for i,(title,ep,time,percent,cls) in enumerate([('Beyond the Blue','S1 E4 · Russian DUB','12m left',48,'alt'),('Summer in Orbit','S1 E1 · Russian DUB','24m left',0,''),('Paper Lanterns','S1 E2 · Russian DUB','7m left',70,'third')]):
        cards.append(f'<a class="continue-card" href="anime-detail.html#player"><div class="landscape {cls}"><span class="play-round">{icon("play")}</span><span class="duration">{time}</span></div>{progress(percent)}<div class="caption"><h3>{title}</h3><p>{ep}</p></div></a>')
    return '<div class="continue-grid">'+''.join(cards)+'</div>'


def build_home():
    hero='<section class="hero"><div class="hero-copy"><span class="eyebrow">Your next escape</span><h2>Summer in Orbit</h2><p>A summer by the sea. A signal from somewhere beyond.</p><div class="meta">2026 &nbsp;·&nbsp; Sci-fi &nbsp;·&nbsp; Season 1 &nbsp;·&nbsp; Russian DUB</div><div class="row">'+btn('Play episode 1','anime-detail.html#player',True,'play')+btn('View anime','anime-detail',cls='ghost')+'</div></div></section>'
    queue=panel('Downloads','<div class="activity"><div class="row between"><h3>Summer in Orbit</h3>'+tag('Active','amber')+'</div><p>Episode 2 · Russian DUB</p>'+progress()+'<div class="row between"><small>744 MB / 1.2 GB</small><small>8.4 MB/s</small></div></div><div class="activity"><h3>Episodes 3 → 4</h3><p>Waiting for the previous episode to finish.</p></div><div class="space-top">'+btn('Open queue','downloads',cls='ghost')+'</div>')
    notices=panel('New episodes','<div class="activity"><div class="row"><div class="tiny-poster art-2"></div><div><h3>Paper Lanterns</h3><p>Episode 3 · Russian DUB</p><small>Added today</small></div></div></div><div class="activity"><div class="row"><div class="tiny-poster art-3"></div><div><h3>The Quiet Forest</h3><p>Season complete</p><small>Added yesterday</small></div></div></div><div class="space-top">'+link('notifications','All notifications →','inline-link')+'</div>')
    return heading('Good evening, Tom','A little closer to your next favourite story.')+hero+'<div class="main-aside"><div>'+section('Continue watching',continue_cards(),'Viewing history','history')+section('Recently added',posters([0,1,2,3]),'View library','anime')+'</div><aside class="stack">'+queue+notices+'</aside></div>'


def build_library(kind):
    if kind=='anime': return build_anime_catalogue()
    title={'anime':'Anime','movies':'Movies','tv':'TV shows'}[kind]
    indices={'anime':[0,1,2,3,1,2,0,3,2,1,3,0],'movies':[4,4,4,4],'tv':[5,5,5,5]}[kind]
    body=heading(title,{'movies':'Your collection of local films.','tv':'Stories that keep you coming back.'}[kind],btn('Source settings','providers',ico='settings',cls='ghost'))+toolbar(kind)
    if kind!='anime': body+=callout('Movie and TV acquisition is unconfigured. These fictional local titles show the library design. '+link('providers','View source settings →','inline-link'))+'<div class="space-top"></div>'
    extra_names={'anime':[("Summer in Orbit",None),("Beyond the Blue",None),("Paper Lanterns",None),("The Quiet Forest",None),("Blue Hour Express",1),("The Lantern Keeper",2),("Starlight Station",0),("Letters from the Woods",3),("A Thousand Small Wishes",2),("The Last Coastal Train",1),("Whispers of Spring",3),("Our Summer Signal",0)],'movies':[("Harbour Light",None),("The Long Way Home",4),("Distant Sun",4),("The Other Horizon",4)],'tv':[("After the Rain",None),("Northbound",5),("The Quiet Street",5),("Night Watch",5)]}
    cards=[]
    for n,(name,reuse) in enumerate(extra_names[kind]):
        idx=indices[n]
        cards.append(poster(idx,None if reuse is None else (name,TITLES[idx][2],TITLES[idx][3])))
    return body+'<div class="row between section"><small>'+str(len(cards))+' sample titles</small><small>All languages · All genres</small></div><div class="poster-grid">'+''.join(cards)+'</div>'+pagination(str(len(cards))+' titles')


def build_anime_catalogue():
    search='<div class="toolbar catalogue-search"><label class="input-wrap grow"><span class="sr-only">Search all anime</span>'+icon('search')+'<input type="search" placeholder="Search all anime…"></label>'+select('Search by',['Title or alias','Reviewed story description'])+btn('Search · preview','#preview',True,'search')+'</div>'
    more=field('Year',options=['All years','2026','2025','2024'])+field('Season',options=['Any season','Winter','Spring','Summer','Autumn'])+field('Format',options=['All formats','TV series','Film','Special'])+field('DUB group',options=['Any available group','Example Studio'])+field('Quality',options=['Any resolution','1080p','720p'])+field('Catalogue source',options=['All known sources','Local catalogue','AniLiberty · sample source'],hint='Source search runs only when explicitly requested. Unknown identities require review.')+btn('Apply · design only','#preview',True)
    filters='<div class="toolbar catalogue-filters">'+select('Genre',['All genres','Adventure','Drama','Fantasy','Sci-fi'])+select('Audio',['All audio','Russian DUB','Original audio'])+select('Availability',['All titles','Downloaded','Not downloaded'])+select('Viewing status',['Any viewing status','Watched','In progress','Not started'])+f'<details class="filters"><summary class="btn ghost">{icon("filter")}More filters</summary><div class="popover">{more}</div></details>'+select('Sort',['Recently updated','Title A–Z','Release year'])+btn('<span class="sr-only">Grid</span>','#main',ico='grid',cls='icon-only')+btn('<span class="sr-only">List</span>','#preview',ico='menu',cls='icon-only')+'</div>'
    cards=[poster(0),poster(1),poster(1,('Blue Hour Express','2026 · Adventure, Drama','12 episodes'),'unavailable'),poster(2,('The Lantern Keeper','2025 · Fantasy, Romance','12 / 12 watched'),'watched'),poster(2),poster(3),poster(0,('Starlight Station','2026 · Sci-fi','12 episodes'),'unavailable'),poster(3,('Letters from the Woods','2024 · Fantasy, Mystery','12 / 12 watched'),'watched'),poster(2,('A Thousand Small Wishes','2026 · Fantasy','12 episodes'),'unavailable'),poster(1,('The Last Coastal Train','2025 · Drama','12 episodes'),'unavailable'),poster(3,('Whispers of Spring','2024 · Slice of life','12 / 12 watched'),'watched'),poster(0,('Our Summer Signal','2026 · Sci-fi','12 episodes'),'unavailable')]
    counts='<div class="catalogue-summary"><span>12 sample titles</span><div class="row wrap">'+tag('4 downloaded','green')+tag('3 watched · no local files','amber')+'</div></div>'
    legend='<div class="catalogue-legend"><span><strong>Downloaded</strong> · At least one episode is available locally.</span><span><strong>Watched</strong> · Finished watching; local files have been removed.</span></div>'
    return heading('Anime','Everything in one place. Find something new or return to a favourite.')+search+filters+counts+'<div class="poster-grid">'+''.join(cards)+'</div>'+pagination('12 titles')+legend


def build_nonlocal_anime(watched=False):
    title='The Lantern Keeper' if watched else 'Blue Hour Express'
    art=2 if watched else 1
    status='Watched' if watched else 'Not downloaded'
    action='Download again' if watched else 'Review download'
    hero=f'<section class="hero detail"><div class="hero-poster"><div class="poster art-{art}" role="img" aria-label="{title} artwork"></div></div><div class="hero-copy"><span class="eyebrow">Anime catalogue</span><h1>{title}</h1><div class="meta">2025 · TV series · 12 episodes · Russian DUB</div><div class="row wrap">{tag(status,"amber" if watched else "")}{tag("No local files")}</div><div class="row wrap">{btn(action,"#review",True,"download")}{btn("Add to watchlist","watchlist",ico="plus",cls="ghost")}</div></div></section>'
    synopsis='<details class="synopsis"><summary>'+icon('info')+'Synopsis '+tag('Hidden to avoid spoilers')+'</summary><p>Original fictional sample copy. The real page keeps reviewed English text and its attribution available on request.</p></details>'
    unavailable='<section class="player-section"><div class="player-toolbar">'+select('Season',['Season 1'])+select('Episode',['Episode 1 · Not downloaded','Episode 2 · Not downloaded'])+select('Preferred voice',['Russian DUB'], 'audio-select')+'</div><div class="player player-empty" id="player"><div class="player-center">'+icon('check' if watched else 'download')+'<h2>'+('You’ve watched this anime' if watched else 'This anime isn’t downloaded yet')+'</h2><p>'+('Your viewing history is saved. Download it again whenever you want to rewatch.' if watched else 'Choose the episodes and DUB you want, then review the download request.')+'</p>'+btn(action,'#review',True,'download')+'</div></div></section>'
    history=panel('Viewing status',kv([('This profile','Tom'),('Status','Completed · 12 / 12 watched' if watched else 'Not started'),('Local episodes','0 / 12'),('Last watched','18 Nov 2026 · sample' if watched else '—')])+'<div class="space-top">'+link('history','Viewing history →','inline-link')+'</div>')
    audio=panel('Audio & source',kv([('Preferred voice','Russian · Example Studio'),('Source','Known catalogue record · sample'),('Metadata','Fictional design specimen')])+'<div class="space-top">'+btn('Inspect source evidence','source-preview',cls='ghost')+'</div>')
    return '<div class="breadcrumbs">'+link('anime','Anime')+' / '+title+'</div>'+hero+synopsis+unavailable+'<div class="two-col">'+history+audio+'</div>'


def build_detail(kind):
    idx={'anime':0,'movie':4,'tv':5}[kind]; title,art,meta,count,target=TITLES[idx]
    crumb=f'<div class="breadcrumbs">{link("anime" if kind=="anime" else ("movies" if kind=="movie" else "tv"),"Library")} / <span>{title}</span></div>'
    hero=f'<section class="hero detail {kind}"><div class="hero-poster"><div class="poster art-{art}" role="img" aria-label="{title} poster"></div></div><div class="hero-copy"><span class="eyebrow">In your library</span><h1>{title}</h1><div class="meta">{meta} &nbsp;·&nbsp; {count}</div><div class="row wrap">{tag("Russian DUB" if kind!="tv" else "Original audio")}{tag("1080p · Original")}{tag("Local file","green")}</div><div class="row wrap">{btn("Play movie" if kind=="movie" else "Play episode 1","#player",True,"play")}{btn("In watchlist","watchlist",ico="check",cls="ghost")}{btn("More","#preview",cls="ghost")}</div></div></section>'
    synopsis='<details class="synopsis"><summary>'+icon('info')+'Synopsis <span class="tag">Hidden to avoid spoilers</span><small>Show English synopsis '+icon('down')+'</small></summary><p>'+('A visiting student joins a coastal observatory for the summer. An unexplained radio signal turns an ordinary season into a search for connection, friendship and the possibilities beyond the horizon.' if kind=='anime' else 'A fictional story created only for this website prototype. This placeholder makes no claim about real catalogue metadata or source availability.')+'</p><p><small>Original sample copy · English · No external metadata connection</small></p></details>'
    audio=panel('Audio & quality',kv([('Playback audio','Russian · Example Studio' if kind!='tv' else 'English · Original'),('File quality','1080p · Original'),('Subtitles','Off'),('Profile rule','Russian preferred')])+'<div class="space-top">'+link('audio-quality','Edit title preferences →','inline-link')+'</div>')
    monitor=panel('Monitoring',kv([('This title',tag('Off')),('Automatic downloads','Off'),('Future DUB upgrades','Off')])+'<p class="space-top">Follow new releases without changing your download queue.</p><div class="space-top">'+btn('Review monitoring','watch-detail',cls='ghost')+'</div>')
    return crumb+hero+synopsis+player(kind)+(callout('No movie/TV acquisition provider is configured. Local playback and acquisition are separate.') if kind!='anime' else '')+'<div class="two-col section space-top">'+audio+monitor+'</div>'+section('You might also like',posters([1,2,3,0]),'Browse all anime','anime')


def build_access():
    intro='<div class="intro"><span class="eyebrow">Mediahouse · Private library</span><h1>All your stories.<br>One place.</h1><p>A home for your anime, films and shows. Your library, your profiles, your pace.</p><p class="space-top"><span class="dot"></span>Household server · sample</p></div>'
    login='<section class="auth-card"><h2>Welcome home</h2><p class="muted">Sign in to your household library.</p>'+field('Username','',hint='Example only. Do not enter real credentials.',disabled=True)+field('Password','',kind='password',disabled=True)+check('Show password', 'Visibility control specimen; input is disabled.')+btn('Enter design preview','profiles',True)+'<p class="small space-top">Need access? Contact your local administrator. Password recovery is local; there is no public email-reset service.</p><div class="space-top">'+link('setup','First installation? View setup →','inline-link')+'</div></section>'
    BODIES['login']='<div class="auth-layout">'+intro+login+'</div>'
    profile_cards=''.join('<a href="index.html" class="profile-card"><span class="avatar big">'+initial+'</span><h3>'+name+'</h3><small>'+caption+'</small></a>' for initial,name,caption in [('T','Tom','Last used'),('G','Guest','Sample profile')])+ '<a href="profile-settings.html" class="profile-card"><span class="avatar big">+</span><h3>Add profile</h3><small>Design only</small></a>'
    BODIES['profiles']='<div style="text-align:center;padding:60px 0"><span class="eyebrow">Mediahouse</span><h1 class="space-top">Who’s watching?</h1><p class="muted space-top">Signed in as Tom · Only your assigned profiles appear here.</p><div class="profile-grid">'+profile_cards+'</div><div class="row" style="justify-content:center">'+btn('Manage profiles','profile-settings',cls='ghost')+btn('Sign out · preview','login',cls='ghost')+'</div></div>'
    setup_steps=panel('Installation steps','<ol class="step-list"><li><span class="step-dot current">1</span><strong>Local administrator</strong><small>Initialize only on a new installation.</small></li><li><span class="step-dot">2</span><strong>Server & storage</strong><small>Verify existing roots and capacity.</small></li><li><span class="step-dot">3</span><strong>First profile</strong><small>Choose language and viewing defaults.</small></li><li><span class="step-dot">4</span><strong>Review installation</strong><small>Optional connections stay off.</small></li></ol>')
    setup_form=panel('Start your household library',field('Local setup code','',disabled=True,hint='Required only by the first-run web flow; not collected here.')+'<div class="two-col">'+field('Administrator name','Tom')+field('Server name','Home library')+'</div><div class="two-col">'+field('Password','',kind='password',disabled=True)+field('Confirm password','',kind='password',disabled=True)+'</div><div class="two-col">'+field('Timezone',options=['Europe/London','UTC'])+field('First profile','Tom')+'</div>'+field('Media root','Private local path',disabled=True,hint='The real setup must verify mount identity, access and capacity.')+callout('Telegram, Gemini and metadata connections are skipped. They can be configured later.')+actions('Review installation','login'))
    BODIES['setup']=heading('First-run setup','A guided web setup concept. An initialized server goes directly to sign in.')+'<div class="main-aside wide-aside"><div>'+setup_form+'</div><aside>'+setup_steps+'</aside></div>'


def build_search_sources():
    BODIES['search']=heading('Search your library','Search titles and aliases. Different canonical titles remain separate.')+'<div class="toolbar"><label class="input-wrap grow"><span class="sr-only">Search query</span>'+icon('search')+'<input type="search" value="summer" placeholder="Search your library"></label>'+btn('Search · preview','#preview',True)+'</div>'+tabs([('All results','#main'),('Anime','anime'),('Movies','movies'),('TV shows','tv')])+ '<div class="row between section"><span class="muted small">2 local matches for “summer”</span>'+btn('Filters','#preview',ico='filter',cls='ghost')+'</div><div class="poster-grid">'+poster(0)+poster(1,('Our Summer Signal','2026 · Sci-fi','1 / 12 episodes'))+'</div>'+pagination('2 matches')+ '<div class="space-top">'+callout('Looking beyond your library? Downloaded and not-downloaded anime appear together in the Anime catalogue. '+link('anime','Browse all anime →','inline-link'),'neutral')+'</div>'
    BODIES['source-preview']=heading('Inspect this source','Source evidence can be reviewed without starting a download.',btn('Back to anime','anime',cls='ghost'))+'<div class="main-aside wide-aside"><div class="stack">'+panel('Summer in Orbit','<div class="row"><div class="tiny-poster art-0"></div><div><span class="eyebrow">Fictional source record</span><h2>Summer in Orbit</h2></div></div>'+kv([('Aliases','Our Summer Signal'),('Source / revision','AniLiberty · demo revision 3'),('Observed','26 Nov 2026 · 18:24'),('Format / year','TV series · 2026'),('Numbering','Season 1 · 12 episodes'),('Audio evidence','Provider-attested Russian voice'),('Canonical mapping',tag('Confirmed · sample','green'))])+'<details class="space-top"><summary>Synopsis and provenance</summary><p class="space-top">Original fictional copy. No imported description is assumed reviewed or automatically visible.</p></details>')+panel('Episode outline',table(['Source episode','Canonical identity','Mapping'],[['1','Season 1 · Episode 1',tag('Confirmed','green')],['2','Season 1 · Episode 2',tag('Confirmed','green')],['3–12','Explicit per-episode review',tag('Review required','amber')]]))+'</div><aside class="stack">'+panel('Next step','<p>A known title can be opened directly. Source evidence never grants acquisition permission.</p><div class="stack tight space-top">'+btn('Open known title','anime-detail',True)+btn('Review mapping · admin','metadata',cls='ghost')+btn('Import observation review','#review',cls='ghost')+'</div>')+callout('If an identity is ambiguous, keep the candidates separate and request an explicit mapping.')+'</aside></div>'


def build_watch_pages():
    list_rows=[]
    for i,status,monitor in [(0,'Watching','Off'),(1,'Watching','Notify only'),(2,'Planned','Off'),(3,'Completed','Off')]:
        title,art,meta,count,target=TITLES[i]
        list_rows.append([f'<div class="row"><div class="tiny-poster art-{art}"></div><div>{link(target,title)}<small>{count}</small></div></div>',select('Viewing status for '+title,[status]+[x for x in ['Planned','Watching','Completed','On hold','Dropped'] if x!=status]),tag(monitor),btn('Monitoring','watch-detail',cls='small-btn ghost')+' '+btn('Remove','#review',cls='small-btn ghost')])
    BODIES['watchlist']=heading('Your watchlist','Viewing plans are personal. Monitoring and automatic acquisition are separate choices.')+tabs([('All · 4','#main'),('Watching · 2','#preview'),('Planned · 1','#preview'),('Completed · 1','#preview'),('On hold','#preview'),('Dropped','#preview')])+toolbar()+table(['Title','Viewing status','Monitoring','Actions'],list_rows)+pagination('4 titles')
    form=panel('What would you like to follow?',field('Title','Summer in Orbit',disabled=True)+field('Reviewed source',options=['AniLiberty · sample feed'])+field('Episode scope',options=['Future episodes only','Existing episodes only','Existing and future episodes'],hint='Future means after the saved availability cutoff, not after a guessed title date.')+switch('Enable monitoring','New watches are notify-only until you explicitly grant automatic acquisition.')+switch('In-app episode notices','Durable profile notices remain independent of Telegram delivery.',True)+switch('Automatically acquire matching episodes','Explicit opt-in. Uses current permission, DUB and quality policy.')+switch('Upgrade to preferred DUB later','Separate opt-in. Completed originals are retained.')+actions('Review monitoring','anime-detail'))
    policy=panel('Effective policy',kv([('Audio','Russian · preferred group'),('Quality order','1080p → 720p'),('Current watch','Off'),('Automatic acquisition','Off'),('Automatic upgrades','Off'),('Scope cutoff','Recorded when confirmed')])+'<div class="space-top">'+link('audio-quality','Review DUB & quality rules →','inline-link')+'</div>')
    BODIES['watch-detail']=heading('Follow Summer in Orbit','Choose what to monitor before reviewing the change.',btn('Back to title','anime-detail',cls='ghost'))+'<div class="main-aside wide-aside"><div>'+form+'</div><aside class="stack">'+policy+callout('Editing a disabled watch must never silently enable it. An unavailable source is shown before confirmation.')+'</aside></div>'


def download_rows():
    return [
        ['<span class="order">1</span>','<strong>Episode 1</strong><small>Russian · Example Studio</small>',tag('Imported','green'),'1.2 GB · Verified',link('anime-detail.html#player','Play','inline-link')],
        ['<span class="order current">2</span>','<strong>Episode 2</strong><small>Russian · Example Studio</small>',tag('Downloading','amber'),'744 MB / 1.2 GB'+progress(),btn('Details','transfer',cls='small-btn ghost')],
        ['<span class="order">3</span>','<strong>Episode 3</strong><small>Russian · Example Studio</small>',tag('Waiting'),'After episode 2 is imported',btn('View order','batch',cls='small-btn ghost')],
        ['<span class="order">4</span>','<strong>Episode 4</strong><small>Russian · Example Studio</small>',tag('Waiting'),'After episode 3 is imported',btn('View order','batch',cls='small-btn ghost')],
    ]


def build_download_pages():
    stats='<div class="stats">'+stat('Downloading','1','One episode active in this sequence')+stat('Transfer speed','8.4 MB/s','Sample instantaneous rate')+stat('Waiting','2','Episodes 3 → 4')+stat('Remaining','2.86 GB','Estimated bytes in this request')+'</div>'
    batchhead='<div class="row between section"><div><h2>Summer in Orbit</h2><p class="muted small">Season 1 · Russian DUB · 1080p · Saved numeric order</p></div><div class="row">'+btn('View request','batch',cls='ghost')+btn('Pause','#review',ico='pause',cls='ghost')+'</div></div>'
    BODIES['downloads']=heading('Downloads','One episode at a time, starting with the earliest unfinished episode.',btn('Scheduling & limits','schedules',ico='clock',cls='ghost'))+stats+tabs([('All · 4','#main'),('Downloading · 1','#preview'),('Waiting · 2','#preview'),('Paused','#preview'),('Completed · 1','history'),('Needs attention','states')])+'<div class="toolbar"><label class="input-wrap grow"><span class="sr-only">Filter downloads</span>'+icon('search')+'<input type="search" placeholder="Filter by title or episode"></label><small>Snapshot · 26 Nov, 18:30</small></div>'+batchhead+table(['Order','Episode','State','Progress / wait reason','Action'],download_rows())+'<div class="space-top">'+callout('Episode 3 starts only after episode 2 is verified and imported. Pausing, cancelling or failing episode 2 holds the later episodes. An explicit skip is required to continue past it.')+'</div>'+pagination('1 request · 4 episodes')
    selection=table(['Select','Episode','Availability','Proposed choice'],[[check('Episode 1',checked=True),'S1 E1',tag('Already local','green'),'Retain existing file'],[check('Episode 2',checked=True),'S1 E2',tag('Eligible'),'Russian · Example Studio · 1080p'],[check('Episode 3',checked=True),'S1 E3',tag('Eligible'),'Russian · Example Studio · 1080p'],[check('Episode 4',checked=True),'S1 E4',tag('Eligible'),'Russian · Example Studio · 1080p'],[check('Episode 5',checked=False),'S1 E5',tag('Unavailable'),'No eligible source observed']])
    review=panel('Review the request',kv([('Canonical title','Summer in Orbit'),('Season','1'),('Selected','Episodes 1-4; episode 1 already local'),('Existing episode','Episode 1 retained'),('Saved order','2 → 3 → 4'),('DUB','Russian · Example Studio'),('Quality','1080p · Original'),('Estimated size','3.6 GB'),('Free after reserve','1.8 TB · sample'),('Permission check',tag('Required at confirmation','amber'))])+'<div class="space-top">'+callout('This page illustrates the state before submission. The linked queue page is an example after submission.')+'</div>'+check('I have reviewed the selected episodes and order.','No unavailable episode is silently skipped.')+ '<div class="actions">'+btn('Back','anime-detail',cls='ghost')+btn('Confirm · design only','#download-confirm',True)+'</div>')
    confirm=modal('download-confirm','Confirm this exact selection','<p>Summer in Orbit · Season 1</p>'+kv([('New downloads','Episodes 2, 3 and 4'),('Execution','2 → verified import → 3 → 4'),('Audio / quality','Russian · Example Studio · 1080p'),('Estimated total','3.6 GB')])+callout('No request is submitted in this static prototype. The next link opens a sample queued state.'),btn('Back to review','#main')+btn('View sample queued state','batch',True))
    BODIES['download-review']=heading('Review downloads','Summer in Orbit · Season 1 · Choose exact episodes before confirming.')+'<div class="main-aside wide-aside"><div class="stack">'+panel('Release preferences','<div class="two-col">'+field('Audio',options=['Russian · Example Studio'])+field('Quality',options=['1080p · Original','720p'])+'</div>'+field('Acquisition provider',options=['AniLiberty · sample reviewed source']))+selection+callout('Unavailable episodes stay visible as gaps. If a saved predecessor fails later, skipping it is a separate reviewed action.')+'</div><aside>'+review+'</aside></div>'+confirm
    BODIES['batch']=heading('Summer in Orbit · request','Created 26 Nov 2026, 18:20 · Sample receipt REQ–0042',btn('All downloads','downloads',cls='ghost'))+'<div class="stats">'+stat('Verified & imported','1 / 4','Episode 1')+stat('Active episode','2','62% transferred')+stat('Waiting in order','3 → 4','No simultaneous series downloads')+stat('Request state','Running','Last update 18:30')+'</div>'+table(['Saved order','Episode','State','Progress / dependency','Open'],download_rows())+'<div class="two-col space-top">'+panel('Sequence controls','<p>Pause or cancel the request through a review. A shared transfer is kept for its other users. Library files are retained.</p><div class="row wrap space-top">'+btn('Pause request','#review',ico='pause')+btn('Cancel request','#cancel-review',cls='danger-btn')+btn('Review explicit skip','#skip-review',cls='ghost')+'</div>')+panel('What happens next?','<ol class="step-list"><li><span class="step-dot current">2</span>Episode 2 finishes, verifies and imports.</li><li><span class="step-dot">3</span>Episode 3 becomes eligible.</li><li><span class="step-dot">4</span>Episode 4 waits for episode 3.</li></ol>')+'</div>'+modal('skip-review','Skip an episode in this sequence?', '<p>A running episode must stop before a skip can be accepted. This action does not delete media or cancel a transfer shared with another request.</p>'+field('Saved position',options=['Episode 2 · currently running','Episode 3 · waiting'])+check('Keep this gap and continue with the next eligible episode.'),btn('Keep order','#main')+btn('Review skip · design only','#review',True))
    details=panel('Episode 2 · The signal returns','<div class="row between"><span class="muted small">744 MB / 1.2 GB</span>'+tag('Downloading','amber')+'</div>'+progress()+'<div class="row between space-top"><strong>62%</strong><span class="muted small">8.4 MB/s · About 1 minute remaining</span></div><div class="space-top">'+kv([('Title','Summer in Orbit · S1 E2'),('DUB evidence','Russian voice · source attestation'),('Quality','1080p · H.264 · AAC'),('Provider','AniLiberty · sample'),('Verification mode','Native pieces + computed checksum'),('Transfer revision','7 · sample'),('Worker heartbeat','18:30 · sample')])+'</div><div class="actions">'+btn('Pause','#review',ico='pause')+btn('Cancel','#cancel-review',cls='danger-btn')+'</div>')
    stages=panel('Import and cleanup','<ol class="step-list"><li><span class="step-dot done">✓</span><strong>Reviewed & admitted</strong><small>Episode 1 imported before episode 2 started.</small></li><li><span class="step-dot current">2</span><strong>Download bytes</strong><small>Single active episode in this title sequence.</small></li><li><span class="step-dot">3</span><strong>Verify media</strong><small>Check bytes and inspect actual media streams.</small></li><li><span class="step-dot">4</span><strong>Import library asset</strong><small>Commit verified file and metadata.</small></li><li><span class="step-dot">5</span><strong>Remove torrent & staging</strong><small>Stop the torrent and clean owned temporary data. Keep the library file.</small></li></ol>')
    BODIES['transfer']=heading('Download details','A readable view of transfer, verification and recovery.',btn('View sequence','batch',cls='ghost'))+'<div class="main-aside wide-aside"><div class="stack">'+details+panel('Recent checkpoints','<div class="timeline-entry"><strong>18:30 · Progress checkpoint saved</strong><p>744 MB transferred. No recovery action required.</p></div><div class="timeline-entry"><strong>18:29 · Transfer started</strong><p>Predecessor imported; schedule and capacity checks passed.</p></div><div class="timeline-entry"><strong>18:20 · Request accepted</strong><p>Single-use review consumed. The request retains its accepted authorization during a long transfer.</p></div>')+'</div><aside>'+stages+'</aside></div>'


def build_personal_pages():
    days=''.join('<div class="day head">'+d+'</div>' for d in ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'])
    # November 2026 starts on Sunday; six weeks keep the final Monday visible.
    cells=list(range(26,32))+list(range(1,31))+list(range(1,7))
    for i,d in enumerate(cells):
        current=6<=i<36
        event=''
        if current and d in [5,12,19,26]: event='<a class="calendar-event amber" href="anime-detail.html">Summer in Orbit<small>S1 E'+str(d//7+1)+' · 18:00</small></a>'
        if current and d in [3,10,17,24]: event='<a class="calendar-event" href="anime-detail.html">Paper Lanterns<small>Broadcast · 20:30</small></a>'
        days+=f'<div class="day {"today" if current and d==26 else ("" if current else "dim")}"><span>{d}</span>{event}</div>'
    cal_toolbar='<div class="row between section"><div class="row">'+btn('‹','#preview',cls='small-btn ghost')+'<h2>November 2026</h2>'+btn('›','#preview',cls='small-btn ghost')+'</div><div class="row">'+select('Calendar scope',['Followed titles','All local titles'])+btn('Today','#preview',cls='ghost')+'</div></div>'
    BODIES['calendar']=heading('Release calendar','Broadcast dates are separate from Russian DUB availability.',btn('Monitoring','watchlist',cls='ghost'))+tabs([('Month','#main'),('Agenda','#agenda')])+cal_toolbar+'<div class="calendar-scroll"><div class="calendar">'+days+'</div></div><div class="row between space-top"><small>Europe/London · Sample schedule observed 26 Nov 2026</small><small>Unknown dates stay unscheduled</small></div><section id="agenda" class="space-top">'+panel('Coming up',table(['Date','Title / episode','Meaning','Source'],[['26 Nov · 18:00',link('anime-detail','Summer in Orbit · S1 E4'),'Broadcast date · DUB timing unknown','Fictional schedule'],['27 Nov · Unknown',link('anime-detail','Paper Lanterns · next episode'),'Waiting for confirmed date',tag('No schedule')]]))+'</section>'
    notices=''
    for ico,title,desc,time,target,unread in [('check','Episode ready to watch','Summer in Orbit · Episode 1 · Russian DUB · 1080p','18:28','anime-detail.html#player',True),('download','Download started','Summer in Orbit · Episode 2 · Episodes 3 and 4 wait in order.','18:29','transfer',True),('bell','A new episode is available','Paper Lanterns · Episode 3. Monitoring is notify-only.','16:40','watch-detail',True),('refresh','Provider recovered','The sample source is available again. Existing paused work stays paused.','Yesterday','providers',False)]:
        notices+=f'<article class="notification {"unread" if unread else ""}"><span class="icon-tile">{icon(ico)}</span><div class="notification-text"><h3>{link(target,title)}</h3><p>{desc}</p><div class="space-top">{link("#review","Mark as read" if unread else "Mark unread","small inline-link")}</div></div><small>{time}<br>{"Unread" if unread else "Read"}</small></article>'
    BODIES['notifications']=heading('Notifications','Updates for Tom’s profile, kept in one place.',btn('Mark visible as read','#review',cls='ghost'))+tabs([('All · 4','#main'),('Unread · 3','#preview'),('Downloads','#preview'),('New episodes','#preview'),('System','#preview')])+'<div class="panel" style="padding:0">'+notices+'</div>'+pagination('4 notices')+'<div class="space-top">'+callout('Telegram delivery is not configured. Your in-app inbox remains available. '+link('notification-settings','Notification preferences →','inline-link'),'neutral')+'</div>'
    hist=table(['Title / episode','Progress','Device / source','Last activity','Action'],[['Beyond the Blue · S1 E4','12m 10s / 24m 10s'+progress(50),'This browser · sample','Today · 17:05',btn('Resume','anime-detail.html#player',cls='small-btn ghost')],['Paper Lanterns · S1 E2','17m / 24m'+progress(70),'Living room · sample','Yesterday · 21:20',btn('Resume','anime-detail.html#player',cls='small-btn ghost')],['The Quiet Forest · S1 E12',tag('Watched','green'),'This browser · sample','24 Nov · 22:15',btn('Open title','anime-detail',cls='small-btn ghost')]])
    receipts=table(['Transfer','Outcome','DUB / source','Retained file','Action'],[['Summer in Orbit · S1 E1',tag('Imported','green'),'Russian · AniLiberty','Original retained',btn('View receipt','transfer',cls='small-btn ghost')],['The Quiet Forest · S1 E12',tag('Imported','green'),'Russian · sample source','Original retained',btn('Open library','anime-detail',cls='small-btn ghost')]])
    BODIES['history']=heading('History','Your viewing progress and durable download receipts.',btn('Clear viewing history','#review',cls='ghost'))+tabs([('Viewing','#viewing'),('Downloads','#receipts')])+'<div class="toolbar">'+select('Date range',['Last 30 days','Last 7 days','All dates'])+'<label class="input-wrap grow"><span class="sr-only">Title filter</span>'+icon('search')+'<input type="search" placeholder="Filter by title"></label></div><section id="viewing">'+hist+'</section>'+pagination('3 viewing entries')+'<section class="space-top" id="receipts">'+section('Download receipts',receipts)+'</section>'+callout('Viewing history and playback positions are planned UI features. Clearing a profile’s viewing history will never delete shared media files.','neutral')
    session=panel('This browser','<div class="row between"><h3>Windows · Current device</h3>'+tag('Concept preview')+'</div>'+kv([('Profile','Tom'),('Capabilities','Browser-dependent'),('Sample session','Beyond the Blue · S1 E4'),('Position','12m 10s'),('Audio / subtitles','Russian / Off'),('Last seen','Today · sample')])+'<div class="row wrap space-top">'+btn('Resume here','anime-detail.html#player',True,'play')+btn('Stop session','#review',cls='ghost')+'</div>')
    BODIES['devices']=heading('Devices & sessions','Viewing progress belongs to your profile; playback sessions belong to each device.',btn('Pair a device','#pair-device',True,'plus'))+callout('Device pairing, playback sessions and cross-device resume are planned. No device is discovered or contacted by this prototype.','neutral')+'<div class="two-col space-top">'+session+panel('Living room','<div class="row between"><h3>TV client</h3>'+tag('Offline')+'</div><p class="space-top">A future TV client can appear here after pairing. Last-seen and capability information must be reported by the client.</p><div class="space-top">'+kv([('Last seen','Yesterday · sample'),('Active session','None'),('Paired profile','Tom')])+'</div><div class="actions">'+btn('Revoke device','#review',cls='danger-btn')+'</div>')+'</div>'+panel('Resume conflicts','<p>If another session changes the position, ask whether to continue from the latest saved point or the current device’s position.</p><div class="row space-top">'+btn('View conflict state','states',cls='ghost')+'</div>')+modal('pair-device','Pair a new device','<p>Enter this short-lived code on the other device, then review its name and capabilities.</p><div class="empty space-top"><strong style="font-size:32px;letter-spacing:8px">DEMO</strong><p>Design code · cannot pair a device</p></div>'+callout('The actual flow needs account approval, expiration, revoke support and profile scoping.'))
    assistant_form=panel('Optional assistant',tag('Not configured')+'<h2 class="space-top">Ask when you want a hand.</h2><p class="space-top">Find a story by description, navigate your library, or prepare an episode selection for your review.</p>'+field('Your explicit request','Try: Find a quiet anime about space…',kind='textarea',disabled=True,hint='Disabled until you configure a service. Ordinary browsing is never sent automatically.')+ '<div class="row between"><small>No endpoint, credentials or model selected</small><button type="button" class="btn primary" disabled>Send request</button></div>')
    examples=panel('Example requests','<div class="stack tight"><div class="panel subtle"><h3>“Find a summer story about friendship.”</h3><p>Returns explained suggestions from reviewed metadata.</p></div><div class="panel subtle"><h3>“Queue episodes 2 to 4 in Russian.”</h3><p>Opens exact selection and review before acquisition.</p></div><div class="panel subtle"><h3>“What is waiting in my queue?”</h3><p>Opens your ordinary download view.</p></div></div>')
    BODIES['assistant']=heading('Assistant','Optional help with the same explicit review steps as the rest of the app.')+'<div class="main-aside wide-aside"><div class="stack">'+assistant_form+callout('Only an explicit request may send the necessary text to a configured model service. Model output cannot authorize downloads or choose identities for you.')+'<div class="row wrap">'+btn('Use local search','search',True,'search')+btn('Review downloads','download-review',cls='ghost')+btn('Configure later · admin','integrations',cls='ghost')+'</div></div><aside>'+examples+'</aside></div>'


def build_setting_pages():
    cards=[]
    settings_icons={'profile-settings':'device','audio-quality':'volume','notification-settings':'bell','accounts':'shield','providers':'download','provider-setup':'link','metadata':'folder','storage':'folder','schedules':'clock','integrations':'spark','backups':'folder','system':'settings','audit':'shield'}
    for group in ['Settings','Administration']:
        section_cards=[]
        for p in PAGES:
            if p['group']!=group or p['key'] in ['settings','provider-setup']: continue
            section_cards.append(link(p['key'],icon(settings_icons.get(p['key'],'settings'))+'<h3>'+p['title']+'</h3><p>'+p['purpose']+'</p>'+tag('Administrator' if group=='Administration' else 'Your profile'),'settings-card'))
        cards.append(section('Your preferences' if group=='Settings' else 'Administration','<div class="settings-grid">'+''.join(section_cards)+'</div>'))
    BODIES['settings']=heading('Settings','Tom · Personal profile · Administrator account')+'<div class="toolbar"><label class="input-wrap grow"><span class="sr-only">Find a setting</span>'+icon('search')+'<input type="search" placeholder="Find a setting… (design only)"></label></div>'+''.join(cards)
    identity=panel('Your profile','<div class="row section"><span class="avatar big" style="margin:0;width:52px;height:52px;font-size:18px">T</span><div><strong>Tom</strong><p>Owned by the signed-in account</p></div>'+btn('Change avatar','#preview',cls='ghost')+'</div>'+field('Profile name','Tom')+'<div class="two-col">'+field('Audio language',options=['Russian','Japanese','English','Any'])+field('Subtitle language',options=['Off by default','English','Russian'])+'</div>'+switch('Use as my default profile','Account ownership remains separate from profile preferences.',True)+switch('Hide synopses until opened','Keep story details out of the browsing experience.',True))
    playback=panel('Playback & appearance',field('Resume behavior',options=['Ask if devices disagree','Use latest saved position','Always start from beginning'])+switch('Autoplay the next available episode','Stops when the next episode is missing; never acquires media.')+switch('Prefer original-quality playback','Explain incompatible formats before offering a conversion.',True)+'<div class="two-col">'+field('Subtitle size',options=['Medium','Small','Large'])+field('Subtitle style',options=['White with dark shadow','White on black'])+'</div>'+field('Display density',options=['Comfortable','Compact'])+switch('Reduce motion','Also respects your operating-system preference.',True))
    BODIES['profile-settings']=heading('Profile & playback','Personal preferences for Tom. Playback settings are part of the planned web client.')+settings_nav('profile-settings')+theme_setting()+'<div class="two-col">'+identity+playback+'</div>'+actions('Review preferences','settings')+'<div class="space-top">'+link('account-settings','Account & session access →','inline-link')+'</div>'
    scopes=panel('Policy scope','<div class="two-col">'+field('Apply rules to',options=['Anime default','Movie default','TV default','Summer in Orbit · title override'])+field('Inheritance',options=['Use profile defaults','Customize this scope'])+'</div><p>A title override must clearly show which values it replaces. Changing a rule does not silently restart paused or cancelled work.</p>')
    dub=panel('Voice & DUB selection',field('Selection mode',options=['Preferred group only','Any eligible voice group','Preferred group, upgrade later','Custom priority tiers','Original audio','Any audio'],hint='Russian subtitles do not satisfy a Russian-voice requirement.')+'<div class="two-col">'+field('Required voice language',options=['Russian','Japanese','English','Any'])+field('Preferred canonical group',options=['Example Studio · design placeholder'],hint='The real picker uses the reviewed DUB registry; never free-text invented identities.')+'</div>'+table(['Tier','Group / source evidence','Wait after local availability'],[['1','Preferred group','0 hours'],['2','Reviewed fallback group','48 hours']])+'<div class="space-top">'+btn('Edit priority order','#preview',cls='ghost')+'</div>'+switch('Retain completed original after upgrade','Upgrade never silently deletes a completed file.',True))
    quality=panel('Video, audio & subtitles',field('Resolution preference order','1080p, 720p')+'<div class="two-col">'+field('Video codecs',options=['H.264 / H.265','H.264 only','Any verified codec'])+field('Audio codecs',options=['AAC / Opus / AC-3','AAC only','Any verified codec'])+'</div><div class="two-col">'+field('HDR policy',options=['Allow SDR and HDR','SDR only','Prefer HDR'])+field('Maximum file size','4',kind='number',hint='GB per episode; empty means no policy size cap.')+'</div>'+field('Subtitle requirement',options=['Not required','Require English','Require Russian'])+switch('Allow deferred probing','Only for explicitly supported sources and reviewed verification mode.'))
    authority=panel('Sources & automation',check('Allow HTTP transfers','Reviewed origins and acquisition permissions still apply.',True)+check('Allow torrent transfers','Finished torrents are removed after verified import; media stays.',True)+field('Provider allowlist / priority','AniLiberty',hint='Uses actual enrolled providers. No movie/TV source is selected.')+field('Queue priority',options=['Normal','Low','High'],hint='Does not change earliest-unfinished ordering within a title sequence.')+switch('Allow automatic acquisition','Requires a separate enabled monitoring grant.')+switch('Allow automatic preferred-DUB upgrades','Separate from ordinary acquisition; originals remain available.'))
    BODIES['audio-quality']=heading('DUB & quality rules','Make the preferred version explicit, with clear fallback behavior.')+settings_nav('audio-quality')+scopes+'<div class="two-col space-top"><div class="stack">'+dub+authority+'</div><div>'+quality+'</div></div>'+actions('Review full policy','settings')+'<div class="space-top">'+link('#review','Reset this scope to inherited defaults','inline-link')+'</div>'
    notification=panel('Choose delivery level',check('All updates','New releases, completion, failures and recovery.',True,True,'notice-mode')+check('Important only','Failures and actions that need attention.',False,True,'notice-mode')+check('Mute external delivery','Keep the durable in-app inbox and monitoring.',False,True,'notice-mode')+'<div class="space-top">'+callout('A queued external delivery rechecks your preference before sending. Uncertain deliveries are not automatically resent.','neutral')+'</div>')
    channels=panel('Channels',kv([('In-app inbox',tag('Available','green')),('Telegram',tag('Not configured')),('Profile binding','None')])+'<div class="row wrap space-top">'+btn('Open inbox','notifications',cls='ghost')+btn('Integration settings · admin','integrations',cls='ghost')+'</div>')
    BODIES['notification-settings']=heading('Notification preferences','Control external delivery while keeping a reliable in-app inbox.')+settings_nav('notification-settings')+'<div class="two-col">'+notification+channels+'</div>'+actions('Review delivery preference','settings')+'<div class="space-top">'+link('watch-detail','Per-title monitoring and notices →','inline-link')+'</div>'


def build_admin_identity_sources():
    users=table(['Account','Role','Assigned profiles','State','Action'],[['Tom',tag('Administrator','amber'),'Tom, Guest',tag('Active','green'),btn('Review access','#account-edit',cls='small-btn ghost')]])
    sessions=table(['Session','Profile','Last activity','Status','Action'],[['This browser','Tom','Today · sample',tag('Current'),btn('Revoke','#review',cls='small-btn ghost')],['Example paired client','Tom','Yesterday',tag('Offline'),btn('Revoke','#review',cls='small-btn ghost')]])
    BODIES['accounts']=heading('Accounts & access','Accounts own profiles. Shared library files do not merge personal progress.',btn('Create account','#account-edit',True,'plus'))+'<div class="toolbar"><label class="input-wrap grow"><span class="sr-only">Find account</span>'+icon('search')+'<input type="search" placeholder="Find an account"></label>'+select('Account status',['All accounts','Active','Disabled'])+'</div>'+users+'<div class="space-top">'+callout('The last active administrator cannot be disabled or demoted. All ownership and role changes require a current authorization check.')+'</div><div class="space-top">'+section('Login sessions',sessions,'Audit log','audit')+'</div>'+modal('account-edit','Review account access',field('Account name','Tom')+field('Role',options=['Administrator','Member'])+field('Profile assignments','Tom, Guest')+switch('Account active','Disabling an owner stops new automatic work.',True)+field('Local password reset','',kind='password',disabled=True,hint='A real password must never be entered in this design prototype.')+callout('The only administrator is protected from disabling or demotion.'),btn('Cancel','#main')+btn('Review changes','#review',True))
    provider=panel('AniLiberty', '<div class="row between"><span class="muted small">Anime acquisition adapter</span>'+tag('Example reviewed feed','amber')+'</div>'+kv([('Media types','Anime only'),('Sample mapping','Summer in Orbit · Season 1'),('Permission','Explicit review required'),('Selected source files','4 · sample'),('Pending mappings','8 · sample'),('Last successful check','26 Nov, 18:24 · sample'),('Cooldown','None in sample')])+'<div class="row wrap space-top">'+btn('Review source','provider-setup',True)+btn('Review feed activation','#review',cls='ghost')+'</div>')
    unconfigured=panel('Movies & TV',tag('No provider configured')+'<p class="space-top">Local movies and television can use the same catalogue and player layouts. Acquisition remains unavailable until you choose a supported source.</p><div class="space-top">'+btn('Source requirements','help',cls='ghost')+'</div>')
    BODIES['providers']=heading('Acquisition providers','Review source capability, permission and exact file mappings before use.',btn('Enroll a source','provider-setup',True,'plus'))+'<div class="two-col">'+provider+unconfigured+'</div><div class="space-top">'+callout('These are design specimens, not a live reading of your server. Metadata access, voice evidence and acquisition permission are separate.')+'</div><div class="space-top">'+panel('Metadata is separate','<p>TVmaze supports series metadata. It does not provide movie or episode downloads. TMDB remains disabled.</p><div class="space-top">'+btn('Catalogue review','metadata',cls='ghost')+ ' '+btn('Connection settings','integrations',cls='ghost')+'</div>')+'</div>'
    source=panel('1. Select the release','<div class="two-col">'+field('Provider',options=['AniLiberty'])+field('Release search','Summer in Orbit')+'</div>'+btn('Preview release · design only','#preview',cls='ghost')+'<div class="space-top">'+kv([('Canonical title','Summer in Orbit · confirmed sample'),('Source release','DEMO–SUMMER–01'),('Format / year','TV series · 2026'),('Quality','1080p · sample'),('Voice evidence','Provider-attested Russian DUB'),('Selection freshness','Recheck before save')])+'</div>')
    mappings=panel('2. Map exact files',table(['Include','File index / display name','Canonical episode','Size'],[[check('File 0',checked=True),'0 · demo-episode-01.mkv',select('Canonical mapping file 0',['Season 1 · Episode 1','Unmapped']),'1.2 GB'],[check('File 1',checked=True),'1 · demo-episode-02.mkv',select('Canonical mapping file 1',['Season 1 · Episode 2','Unmapped']),'1.2 GB'],[check('File 2',checked=True),'2 · demo-episode-03.mkv',select('Canonical mapping file 2',['Season 1 · Episode 3','Unmapped']),'1.2 GB'],[check('File 3',checked=True),'3 · demo-episode-04.mkv',select('Canonical mapping file 3',['Season 1 · Episode 4','Unmapped']),'1.2 GB']])+'<p class="space-top">File names are display evidence. Review the exact file index, episode identity, size and verification information; numbering is never inferred silently.</p><details class="space-top"><summary>Verification evidence</summary><p class="space-top">The actual review shows current torrent information, selected-file evidence and the supported verification mode. Unknown pretrusted hashes or stream indices are never invented.</p></details>')
    permission=panel('3. Permission & activation',field('Acquisition permission basis','',hint='Explicit reviewed permission for this source.')+field('Permission expiry','',kind='date')+check('The displayed voice evidence is appropriate for this source.')+check('I have reviewed each selected file and canonical episode.')+callout('Save the feed disabled. Enabling polling is a separate review and may activate existing automatic watch grants.')+'<div class="actions">'+btn('Back','providers')+btn('Review & save disabled','#review',True)+'</div>')
    BODIES['provider-setup']=heading('Enroll an anime source','Exact release, exact episodes, explicit permission.',btn('All providers','providers',cls='ghost'))+'<div class="main-aside wide-aside"><div class="stack">'+source+mappings+'</div><aside>'+permission+'</aside></div><div class="space-top">'+panel('4. Separate activation review','<p>Once a reviewed source is saved, inspect its mappings, permission and existing watch grants before enabling polling.</p><div class="space-top">'+btn('Preview activation review','#review',cls='ghost')+'</div>')+'</div>'
    metadata_search=panel('Source observation','<div class="two-col">'+field('Metadata source',options=['TVmaze · not configured','Local reviewed records'])+field('Title search','Summer in Orbit')+'</div>'+btn('Preview observation · design only','#preview',cls='ghost')+'<div class="space-top">'+kv([('Source record','Fictional design record · revision 3'),('Observed','26 Nov 2026 · 18:24'),('Identity','TV series · 2026'),('Aliases','Summer in Orbit / Our Summer Signal'),('Schedule freshness','Sample only')])+'</div><div class="space-top">'+btn('Review observation import','#review',cls='ghost')+'</div>')
    identity=panel('Title identity',field('Canonical match',options=['Summer in Orbit · 2026 · TV series','Create a separate identity','Leave unmapped'])+callout('A matching title string is a suggestion, not proof. Separate editions, specials and split seasons stay distinct until reviewed.')+'<div class="space-top">'+btn('Review title mapping','#review',True)+'</div>')
    outline=panel('Episode outline',table(['Source','Canonical identity','Confidence / action'],[['Season 1 · 1',select('Episode one',['Season 1 · Episode 1','Unmapped']),tag('Explicit sample mapping')],['Season 1 · 2',select('Episode two',['Season 1 · Episode 2','Unmapped']),tag('Explicit sample mapping')],['Special · Unknown',select('Special mapping',['Leave unmapped','Create distinct special']),tag('Needs review','amber')]])+'<div class="row between space-top"><small>Outline preview · 3 sample rows; complete outline must be paginated.</small>'+btn('Review episode mappings','#review',cls='ghost')+'</div>')
    synopsis=panel('English synopsis review',tag('Unreviewed','amber')+field('Full synopsis','An original sample paragraph about a student joining a coastal observatory, discovering an unexplained signal, and finding friendship over one memorable summer.',kind='textarea',hint='Preserve the source attribution and original observation revision.')+kv([('Attribution','Original fictional design copy'),('Language','English'),('User display','Hidden until explicitly opened')])+check('I have reviewed the full English text and its attribution.')+'<div class="space-top">'+btn('Review synopsis approval','#review',True)+'</div>')
    BODIES['metadata']=heading('Catalogue & metadata review','Identity, episode mapping and synopsis approval are independent reviews.')+callout('TVmaze and TMDB are not connected in this design. This page illustrates a future review session.','neutral')+'<div class="two-col space-top"><div class="stack">'+metadata_search+outline+'</div><div class="stack">'+identity+synopsis+'</div></div>'


def build_admin_operations():
    root=panel('Primary media root','<div class="row between"><h3>Media library</h3>'+tag('Healthy · sample','green')+'</div>'+progress(54)+kv([('Capacity','4 TB'),('Used','2.16 TB'),('Free','1.84 TB'),('Reserved for active work','3.6 GB'),('Capacity reserve','40 GB'),('Mount identity','Matches enrolled root · sample'),('Last scan','26 Nov, 06:00 · sample')])+'<div class="row wrap space-top">'+btn('Review scan','#review',ico='search')+btn('Review reattachment','#review',cls='ghost')+'</div>')
    results=panel('Latest integrity scan',kv([('Healthy assets','136'),('Missing assets','0'),('Corrupt assets','0'),('Unknown files','2'),('Owned staging','1 active transfer')])+'<p class="space-top">Unknown files stay untouched. Scanning does not adopt files into the library or delete anything.</p><div class="space-top">'+btn('Inspect scan results','#scan-results',cls='ghost')+'</div>')
    largest=table(['Title','Stored bytes','Files','Sharing'],[['Summer in Orbit','1.2 GB','1','Shared library bytes'],['The Quiet Forest','14.4 GB','12','One physical copy'],['Harbour Light','18 GB','1','One physical copy']])
    BODIES['storage']=heading('Storage & library health','Capacity and integrity without automatic deletion.')+'<div class="two-col">'+root+results+'</div><div class="space-top">'+section('Library footprint',largest)+'</div>'+callout('Per-title totals may overlap when assets are shared. A missing mount is a root-level problem; it must not mark every title as missing.')+'<div class="space-top">'+link('backups','Backup and media protection →','inline-link')+'</div>'+modal('scan-results','Scan result details',kv([('Scan state','Completed · sample'),('Unknown files','2 · retained untouched'),('Corrupt assets','None in sample'),('Root health','Verified before asset checks')])+'<p class="space-top">Real results show redacted relative names and explicit review actions. Retention, bulk adoption and automated cleanup are later work.</p>')
    windows=panel('Download windows',field('Timezone',options=['Europe/London','UTC'])+switch('Limit downloads to scheduled windows','When off, admission is allowed all day.')+table(['Days','From','Until'],[['Monday–Friday',field('Weekday start','00:00',kind='time'),field('Weekday end','07:00',kind='time')],['Saturday–Sunday',field('Weekend start','00:00',kind='time'),field('Weekend end','23:59',kind='time')]])+'<div class="space-top">'+btn('Add a window','#preview',ico='plus',cls='ghost')+'</div>'+field('Outside scheduled windows',options=['Defer new work until next window'],hint='Overnight windows and daylight-saving changes are evaluated in the selected timezone.'))
    limits=panel('Bandwidth & capacity','<div class="two-col">'+field('Global limit','0',kind='number',hint='MB/s · 0 means unlimited.')+field('Active-transfer slots','2',kind='number',hint='Different titles may run together.')+'</div><div class="two-col">'+field('HTTP limit','0',kind='number',hint='MB/s')+field('Torrent limit','0',kind='number',hint='MB/s')+'</div>'+field('Free-space reserve','40',kind='number',hint='GB left unused on the library root.')+callout('Increasing slots never makes episodes from one ordered title request download simultaneously.')+ '<div class="space-top">'+kv([('Sample effective schedule','All day'),('Next eligible time','Now'),('Capacity wait','None')])+'</div>')
    BODIES['schedules']=heading('Scheduling & bandwidth','Control when work can start without changing episode order.')+'<div class="two-col">'+windows+limits+'</div>'+actions('Review schedule & limits','downloads')
    backupstats='<div class="stats">'+stat('Metadata backup','Ready','Sample status; no backup run')+stat('Latest bundle','26 Nov','06:00 · sample')+stat('Media included','No','Separate media protection needed')+stat('Off-host copy','Not set','Choose a destination later')+'</div>'
    bundles=table(['Bundle','Version / schema','Size','Verification','Action'],[['Sample · 26 Nov 2026','0.15.0 / 0017','12 MB',tag('Verified specimen','green'),btn('Review verification','#review',cls='small-btn ghost')],['Sample · 25 Nov 2026','0.15.0 / 0017','11 MB',tag('Not rechecked'),btn('Inspect','#preview',cls='small-btn ghost')]])
    restore=panel('Restore to a separate database',field('Backup bundle',options=['26 Nov 2026 · sample verified bundle'])+field('Separate empty target','',disabled=True,hint='Restore must never overwrite the running database.')+check('Target is separate, empty and compatible.')+check('Version and schema match the selected restore path.')+check('Services and jobs remain suspended until operator review.')+callout('Restored sessions, integrations, feeds, watches and pending approvals stay quarantined. Pairing and activation must be reviewed again.')+'<div class="space-top">'+btn('Review restore procedure','#review',cls='ghost')+'</div>')
    backupsettings=panel('Backup destination & coverage',kv([('Protected destination','Private local directory · not displayed'),('Schedule','Local operator policy · not configured here'),('Media files','Excluded'),('Credentials / private state','Protected according to backup contract'),('Automatic pruning','Off')])+'<p class="space-top">This website should expose status and guided review. Physical-server recovery, off-host storage and media backup choices remain operator follow-up work.</p><div class="space-top">'+btn('Review metadata backup','#review',True)+'</div>')
    BODIES['backups']=heading('Backup & restore','Protect configuration and metadata; plan media backups separately.')+backupstats+bundles+'<div class="two-col space-top">'+backupsettings+restore+'</div>'
    healthcards='<div class="stats">'+stat('API','Ready','Sample health snapshot')+stat('Database','Ready','Sample response 8 ms')+stat('Worker','Healthy','Sample heartbeat 18:30')+stat('Storage','Mounted','Sample identity verified')+'</div>'
    service_table=table(['Service','State','Last observation','Action'],[['Acquisition worker',tag('Running specimen','green'),'26 Nov · 18:30',link('downloads','Queue','inline-link')],['Provider polling',tag('Sample configured feed'),'26 Nov · 18:24',link('providers','Providers','inline-link')],['Telegram',tag('Disabled'),'Not configured',link('integrations','Settings','inline-link')],['Gemini',tag('Disabled'),'Not configured',link('integrations','Settings','inline-link')],['Metadata',tag('Disabled'),'No credential configured',link('metadata','Review','inline-link')]])
    BODIES['system']=heading('System health','Read-only sample diagnostics. This page does not inspect your actual server.',btn('Diagnostic export · preview','#preview',cls='ghost'))+healthcards+service_table+'<div class="two-col space-top">'+panel('Application & deployment',kv([('Application baseline','0.15.0'),('Schema baseline','0017_transfer_notices'),('Current development','Windows + WSL'),('Planned server','Ubuntu Server 26.04 LTS'),('Physical acceptance','Pending server availability'),('Last queue outcome','Sample verified import')]))+panel('Attention & recovery','<div class="activity"><h3>No live integration configured</h3><p>Optional services are available to configure later.</p></div><div class="activity"><h3>Production hardware acceptance pending</h3><p>Disk mounts, performance and overnight operation need checking on the physical server.</p></div><div class="activity"><h3>Read diagnostics in context</h3><p>No private paths, credentials or media URLs belong in exported diagnostics.</p></div>')+'</div><div class="space-top">'+btn('Open audit log','audit',cls='ghost')+'</div>'
    auditrows=[['26 Nov · 18:20','Tom','Download request accepted','Episodes 2 → 3 → 4',tag('Sample success','green'),btn('Details','#audit-detail',cls='small-btn ghost')],['26 Nov · 18:18','Tom','Policy reviewed','Russian voice · preferred group',tag('Sample success','green'),btn('Details','#audit-detail',cls='small-btn ghost')],['26 Nov · 18:12','Tom','Source mapping reviewed','Exact source files 0–3',tag('Sample success','green'),btn('Details','#audit-detail',cls='small-btn ghost')]]
    BODIES['audit']=heading('Audit log','Review account, source, policy and acquisition decisions.',btn('Export redacted view · preview','#preview',cls='ghost'))+'<div class="toolbar">'+select('Actor',['All actors','Tom','System'])+select('Action',['All actions','Account access','Policy review','Source mapping','Acquisition'])+select('Outcome',['All outcomes','Success','Rejected','Expired'])+field('From date','2026-11-01',kind='date')+'</div>'+table(['Time','Actor','Action','Summary','Result','Open'],auditrows)+pagination('3 sample events')+'<div class="space-top">'+callout('Audit records are read-only and redacted. Do not display credentials, signed resource URLs or raw model requests. Retention policy must be documented before production.','neutral')+'</div>'+modal('audit-detail','Review receipt',kv([('Actor','Tom · sample account'),('Action','Download request accepted'),('Before','No request for episodes 2–4'),('After','Saved sequence 2 → 3 → 4'),('Receipt','REQ–0042 · sample'),('Authorization','Current session / reviewed dependencies'),('Outcome','Sample accepted state')]))


def build_integrations():
    def integration_card(name,description,fields,extra=''):
        return panel(name,'<div class="row between"><span class="muted small">'+description+'</span>'+tag('Disabled / unconfigured')+'</div><div class="space-top">'+fields+'</div>'+switch('Enable '+name,'A real implementation requires reviewed configuration and a separate test.')+extra+'<div class="row wrap space-top">'+btn('Review configuration','#review',cls='ghost')+'<button type="button" class="btn" disabled>Test connection</button></div>')
    telegram=integration_card('Telegram','Optional messaging and guided requests',field('API endpoint','',disabled=True,hint='Set explicitly when connecting. No personal connection is built in.')+field('Private credential reference','',disabled=True,hint='Never display the bot token.')+field('Current binding',options=['No linked profile'],disabled=True),'<div class="space-top">'+btn('Pairing & revoke design','#telegram-pair',cls='ghost')+'</div>')
    gemini=integration_card('Gemini','Explicit requests only; read-only proposals',field('Service endpoint','',disabled=True)+field('Model','',disabled=True,hint='No default model is hard-coded.')+field('Private credential reference','',disabled=True)+'<div class="two-col">'+field('Request budget','',kind='number',disabled=True)+field('Cooldown','',kind='number',disabled=True)+'</div>')
    metadata=integration_card('TVmaze metadata','Series/anime metadata; not acquisition',field('Connection endpoint','',disabled=True,hint='A reviewed metadata connection supplies observations, not download authority.')+field('Rate / cache policy',options=['Provider-appropriate limits'],disabled=True))
    restore=panel('After a restore',tag('Connections stay suspended','amber')+'<p class="space-top">Review restored settings and permissions, then create fresh pairing before reactivation. No bot message or model request is sent automatically.</p><div class="space-top">'+btn('Restore guidance','backups',cls='ghost')+'</div><hr style="border:0;border-top:1px solid var(--line);margin:24px 0"><h3>TMDB</h3><p class="space-top">Disabled. You chose to leave credential-based TMDB integration out for now.</p>')
    BODIES['integrations']=heading('Optional integrations','Connect services when you are ready. No personal links, credentials or model are embedded.')+callout('All fields for private connection data are disabled in this prototype. Nothing is tested, sent, paired or enabled.')+'<div class="two-col space-top"><div class="stack">'+telegram+metadata+'</div><div class="stack">'+gemini+restore+'</div></div>'+modal('telegram-pair','Link a profile later','<p>After an administrator configures and tests the bot, an authenticated profile can create a short-lived pairing code.</p>'+kv([('Current state','Unconfigured'),('Example pairing code','DEMO · unusable'),('Profile','Tom'),('Revocation','Always available after pairing')])+'<p class="space-top">Replacing a link or restoring a server invalidates old capabilities and pending approvals.</p>')


def build_help_states():
    faq=[('How does episode order work?','The earliest unfinished episode starts first. The next begins after verified import. A paused, failed or cancelled predecessor holds later episodes until a reviewed resume or explicit skip.'),('What does Russian DUB mean?','Russian spoken audio is required by the selected voice policy. Russian subtitles alone do not satisfy that rule. Source attestation and actual stream evidence should be clearly distinguished.'),('Does Next download an episode?','No. Next selects the next episode. If it is unavailable, the player shows its state and an explicit route to download review.'),('What happens to finished torrents?','After verification and committed import, the torrent is stopped and removed and owned temporary staging is cleaned. The library file is retained.'),('What does Original quality mean?','Play the stored media without an unnecessary quality reduction when the device supports it. If a codec is incompatible, explain the limitation and offer an explicit supported option.'),('Why are movie and TV downloads unavailable?','No acquisition provider has been chosen for movies or TV. Their local library and title-page designs are included, with the source gap visible.'),('Do I need Telegram or Gemini?','No. Both integrations remain optional and unconfigured. The website exposes ordinary search, download review and settings without them.'),('What is planned beyond this prototype?','Streaming endpoints, viewing progress, device sessions, first-run web orchestration and the real frontend bindings still need implementation. The prototype does not change the application.')]
    faqs=''.join('<details class="panel"><summary>'+q+'</summary><p class="space-top">'+a+'</p></details>' for q,a in faq)
    shortcut=table(['Scope','Shortcut','Behavior'],[['Website','Tab / Shift+Tab','Move between focusable elements'],['Native input / menu','Enter / Space / arrow keys','Standard control navigation'],['Player · planned','Space / K','Play or pause when player has focus'],['Player · planned','← / →','Seek within the focused player'],['Player · planned','M / F / Esc','Mute / fullscreen / leave fullscreen']])
    BODIES['help']=heading('Help & shortcuts','A few clear rules for a calm viewing experience.')+'<div class="main-aside wide-aside"><div class="stack">'+faqs+panel('Keyboard support',shortcut+'<p class="space-top">Only native navigation works in this HTML/CSS prototype. Player and custom keyboard shortcuts require the real frontend.</p>')+'</div><aside class="stack">'+panel('Useful places','<div class="stack tight">'+btn('Browse anime','anime',cls='ghost')+btn('Download manager','downloads',cls='ghost')+btn('DUB preferences','audio-quality',cls='ghost')+btn('System health · admin','system',cls='ghost')+btn('UI state gallery','states',cls='ghost')+'</div>')+panel('Local support','<p>Contact the household administrator for access or storage problems. No public registration, remote support upload or email-reset service is assumed.</p>'+kv([('Website concept','01 · 26 Nov 2026'),('Backend baseline','0.15.0'),('Environment','Local static design')]))+'</aside></div>'
    states=[
        ('Loading', '<div aria-label="Loading specimen"><div class="skeleton tall"></div><div class="skeleton"></div><div class="skeleton" style="width:65%"></div></div>'),
        ('Empty library','<p>Your first title will appear here after a verified import.</p>'+btn('Browse all anime','anime',True)),
        ('No matching results','<p>No titles match these filters. Keep the query visible and offer a clear reset.</p>'+btn('Clear filters · preview','#preview')),
        ('Source temporarily offline','<p>Local media is still available. Show last success and a retry time; do not spin forever.</p>'+btn('Open local library','anime')),
        ('403 · Access restricted','<p>This account cannot open administrator settings.</p>'+btn('Go home','home')),
        ('404 · Item not found','<p>The link may be old or the item may no longer be visible to this profile.</p>'+btn('Search library','search')),
        ('Your session expired','<p>Sign in again. Old pending confirmations must be discarded.</p>'+btn('Sign in','login',True)),
        ('Episode not downloaded','<p>Keep the player frame and title context. Do not start acquisition from a playback click.</p>'+btn('Review downloads','download-review')),
        ('Episode downloading','<p>Show real progress and the reason playback is not ready.</p>'+progress()+ '<div class="space-top">'+btn('View transfer','transfer')+'</div>'),
        ('Unsupported playback format','<p>This browser cannot play the stored codec. Explain compatibility and offer an explicit supported path.</p>'+btn('Device details','devices')),
        ('Preferred DUB pending','<p>An episode exists, but the chosen voice policy has no eligible version yet.</p>'+btn('Inspect audio policy','audio-quality')),
        ('Missing storage root','<p>The media mount is unavailable. Do not mark the entire collection missing or recreate the root.</p>'+btn('Storage health','storage')),
        ('Review expired or changed','<p>The source, policy, permission or session changed. Build a fresh review; do not reuse an old confirmation.</p>'+btn('Start new review','download-review')),
        ('Unsaved changes','<p>Let the user return to the form or explicitly discard the draft before navigating away.</p>'+btn('Keep editing','#main')+' '+btn('Discard · specimen','#preview',cls='ghost')),
        ('Cancel a request','<p>Explain shared transfers, retained history and the effect on later episodes.</p>'+btn('Open cancellation dialog','#cancel-review',cls='danger-btn')),
        ('Restore suspended','<p>Sessions and external work remain quarantined until explicit operator review.</p>'+btn('Restore review','backups')),
        ('Resume conflict','<p>Latest saved position: 12:10. This device: 08:42. Ask which position to use.</p>'+btn('Use latest · specimen','#preview')+' '+btn('Use device · specimen','#preview',cls='ghost')),
        ('Acknowledgement / live region','<div role="status" class="callout good">Specimen: “Preferences saved.” Never show success before the actual server response.</div>'),
        ('No device paired','<p>Show how to pair and explain that the other client must explicitly approve the connection.</p>'+btn('Pairing design','devices')),
        ('Uncertain external delivery','<p>A message may have been delivered. Do not silently retry. Preserve the in-app event and show the receipt state.</p>'+btn('Notification inbox','notifications')),
    ]
    gallery='<div class="three-col state-gallery">'+''.join(panel(a,b) for a,b in states)+'</div>'
    BODIES['states']=heading('Empty, error & confirmation states','A review gallery for states reused across the website. This is not a product menu page.')+gallery


def build_plan():
    groups=defaultdict(list)
    for p in PAGES: groups[p['group']].append(p)
    page_count=len(PAGES)
    body='<div class="design-intro"><span class="eyebrow">Mediahouse · Website design plan · 26 November 2026</span><h1>One library.<br>A complete website.</h1><p>'+str(page_count)+' screen templates, one shared design system. Dark charcoal, warm amber, portrait-led browsing and the embedded player you selected.</p><div class="row wrap space-top">'+btn('Start at Home','home',True,'home')+btn('Open anime player','anime-detail',ico='play')+btn('Plain-text plan','site-plan.txt',cls='ghost')+'</div></div>'
    body+=callout('This entire folder is a separate design artifact. Application code, data, services and live connections are untouched. HTML links work offline; filters, playback, saved settings and acquisition are visual specimens.')
    body+='<section class="space-top">'+section('Site map','<ol class="plan-toc">'+''.join('<li><a class="inline-link" href="#'+p['key']+'">'+p['title']+'</a></li>' for p in PAGES)+'</ol>')+'</section>'
    for group,pages in groups.items():
        body+='<section class="plan-group"><h2>'+group+' <span class="muted small">'+str(len(pages))+' screens</span></h2><div class="map-grid">'+''.join(link(p['key'],'<strong>'+p['title']+'</strong><small>'+p['purpose']+'</small>','map-card') for p in pages)+'</div></section>'
    workflows=[('Start viewing','login → profiles → Home → anime → title/player','Choose profile, exact title and local episode; no acquisition on Play.','anime-detail'),('Acquire a season selection','Anime catalogue → title/source preview → download review → request → transfer','Show exact selection and DUB, confirm once, then earliest unfinished episode first.','download-review'),('Follow future releases','Watchlist → monitoring review → notifications → title','Notify-only default; automatic acquisition and upgrades are separate explicit grants.','watch-detail'),('Enroll a source','Providers → enrollment → mapping/permission review → save disabled → activation review','Exact file indexes and episode identities. Saving never enables polling.','provider-setup'),('Maintain the server','Settings → storage/system → diagnostics/backups/audit','Read-only health first; non-destructive scans and separate-database restore.','system')]
    body+='<section class="space-top">'+section('Primary journeys',table(['Journey','Linked screens','Rule','Inspect'],[[a,b,c,link(d,'Open','inline-link')] for a,b,c,d in workflows]))+'</section>'
    body+=panel('Shared shell & interaction contract','<ul>'+''.join('<li>'+esc(s)+'</li>' for s in SHARED)+'</ul><p>On compact screens, the sidebar becomes a native expandable menu. Grids reduce from 5–6 columns to 2–3. Side panels stack below content. Wide data tables and calendars scroll within their own region. Player controls wrap without an episode grid.</p><p class="space-top">Navigation is real. Native dropdowns, checkboxes and disclosures can be inspected. Filtering, sorting and mutation are not implemented; a design dialog explains this. CSS target dialogs are layout specimens, not production focus-trapped modal implementations.</p>')
    components=[('Sidebar / navigation','Fixed aside + semantic nav / native details on mobile','Sidebar, Sheet, Breadcrumb'),('Buttons / filters / fields','Labelled native inputs, selects, checkboxes and links','Button, Input, Select, Checkbox, Switch'),('Lists / table / status','Semantic table, article, progress specimen and status chips','Table, Card, Badge, Progress, Skeleton'),('Tabs / menus / details','Linked view tabs, details/summary and select','Tabs, DropdownMenu, Accordion, Popover'),('Review / feedback','CSS-target preview dialog and shared state gallery','Dialog, AlertDialog, Alert, Sonner'),('Player','Custom media frame, episode/voice selectors and accessible control targets','Button, Select, Slider, Tooltip; media engine separately')]
    body+='<section class="space-top">'+section('shadcn-inspired component plan',table(['Pattern','This HTML/CSS prototype','Later implementation'],components))+'</section><p class="app-note">No shadcn package or React component is installed. This prototype mirrors the accepted visual language with native HTML and CSS. Component choices remain subject to actual frontend implementation.</p>'
    palette=[('Background','#101214'),('Surface','#191C20'),('Borders','#30353B'),('Primary text','#F1F0EC'),('Muted text','#A9ADB3'),('Accent','#E3B778')]
    body+=panel('Visual system · Default theme','<p>The only included theme is Default: the approved charcoal-and-amber design. Its shared colour tokens live in <code>themes/default.json</code>; the design builder generates the CSS used by every page. Layout and appearance are separated so later designs can supply another theme without rebuilding each page.</p><p class="space-top">Appearance is shown in Profile & playback. Additional themes, a working selector and saved profile preferences are deferred until you supply their designs and authorize app implementation. No alternative palette is included.</p><p class="space-top">System sans-serif type; 14px base text; 30px page headings; 8–12px surface radii. Artwork and video controls retain suitable contrast independently of page colours.</p><div class="swatches">'+''.join('<div class="swatch"><span style="background:'+v+'"></span><small>'+n+'<br>'+v+'</small></div>' for n,v in palette)+'</div><div class="space-top">'+btn('View Appearance','profile-settings.html#appearance',cls='ghost')+'</div>')
    body+='<div class="two-col space-top">'+panel('Accessibility requirements','<ul><li>Keyboard access, skip link, visible focus and semantic page landmarks.</li><li>Labels for every input and icon-only action; status is conveyed by text as well as colour.</li><li>Actual dialogs must trap and restore focus, close with Escape and announce results.</li><li>Actual player must expose keyboard shortcuts, accessible transport state and subtitle controls.</li><li>Respect reduced motion; support zoom, 360px mobile screens and native form behavior.</li><li>Loading, error and stale-review states must be announced without false success.</li></ul>')+panel('Prototype state model','<ul><li>All catalogue entries and observations are fictional samples.</li><li>One reusable anime title template demonstrates all anime details. Cards may lead to that common template.</li><li>The review screen shows a before-submission state; queue screens illustrate the saved request afterward.</li><li>Summer in Orbit: episode 1 imported, episode 2 at 62%, episodes 3–4 waiting.</li><li>All optional integrations are unconfigured specimens. Health/capacity figures are not server measurements.</li><li>Movie and TV layouts cover local media; acquisition remains unconfigured.</li></ul>')+'</div>'
    body+='<section class="space-top">'+section('Scope and remaining implementation','<ul>'+''.join('<li>'+esc(s)+'</li>' for s in BOUNDARIES)+'</ul>')+'</section>'
    body+='<section class="space-top"><h2>Every page and element</h2><p class="muted space-top">Each page below has a rendered HTML specimen. State lists and interaction rules describe what production implementation must support; a static specimen does not implement those behaviors.</p></section>'
    body+='<div class="space-top">'+panel('Anime catalogue: one place, independent labels','<p>Downloaded and not-downloaded titles share the same grid and search. A <strong>Downloaded</strong> badge means at least one local episode exists; the episode count shows whether the season is complete. A <strong>Watched</strong> badge remains when a profile has finished the anime and the local files have been removed. A title that has never been watched and is not local has no poster badge.</p><p class="space-top">Availability and viewing status are independent. If a watched title is still local, show Downloaded as the availability badge and retain its completed history. File removal does not clear profile history, and this design introduces no automatic deletion.</p><div class="row wrap space-top">'+btn('Combined Anime catalogue','anime',True)+btn('Not downloaded title state','anime-detail-unavailable.html',cls='ghost')+btn('Watched, files removed','anime-detail-watched.html',cls='ghost')+'</div><p class="space-top">Both extra HTML views reuse the anime title template. Unified catalogue aggregation and durable viewing history still require later implementation; no application data model is changed here.</p>')+'</div>'
    for n,p in enumerate(PAGES,1):
        body+='<article class="plan-page" id="'+p['key']+'"><div class="row between"><span class="eyebrow">'+str(n).zfill(2)+' / '+p['group']+'</span>'+btn('Open page',p['key'],cls='small-btn ghost')+'</div><h2>'+p['title']+'</h2><p>'+p['purpose']+'</p><div class="row wrap space-top">'+tag(p['access'])+tag(p['file'])+'</div><h3>Required elements</h3><ul>'+''.join('<li>'+esc(e)+'</li>' for e in p['elements'])+'</ul><h3>Required states</h3><p>'+esc(' · '.join(p['states']))+'</p><h3>Dialogs and behavior</h3><p>'+esc(p['dialogs'])+'</p><h3>Implementation boundary</h3><p>'+esc(p['readiness'])+'</p></article>'
    body+=panel('Design references','<p>The browsing hierarchy follows the anime UX research already recorded in the design folder. The player pattern follows your supplied screenshot. The original generated artwork is decorative, local and fictional.</p><ul><li><a href="https://anilist.co/search/anime" class="inline-link">AniList browse reference</a></li><li><a href="https://www.crunchyroll.com/videos/popular" class="inline-link">Crunchyroll browse reference</a></li><li><a href="https://ui.shadcn.com/docs/components" class="inline-link">shadcn component reference</a></li></ul><p>No external scripts, fonts or images load when these pages are opened. The links above are explicit reference links only.</p>')
    p=dict(key='design-plan',title='Website plan & complete element inventory',group='Design',purpose='Review the whole website before integration.',elements=SHARED,states=['Static page map'],access='Design review',readiness='HTML/CSS only',dialogs='No app behavior',file='design-plan.html')
    return shell(p,body)


def write_inventory():
    data={'title':'Mediahouse website design plan','date':'2026-11-26','page_template_count':len(PAGES),'shared':SHARED,'boundaries':BOUNDARIES,'pages':PAGES,'anime_title_variants':[{'file':'anime-detail-unavailable.html','state':'Not downloaded; playback unavailable until reviewed acquisition and verified import'},{'file':'anime-detail-watched.html','state':'Watched history retained; local files absent; explicit download-again action'}],'catalogue_badge_rules':{'downloaded':'At least one local episode; show partial count independently','watched':'Profile completed viewing and no local files remain','unwatched_nonlocal':'No poster badge; text says Not downloaded','watched_and_local':'Downloaded badge; completed history remains in viewing status'}}
    data['theme']={'included':['default'],'definition':'themes/default.json','appearancePage':'profile-settings.html#appearance','futureThemes':'User designs later; selector and persisted profile preference deferred','applicationChanges':False}
    (DIST/'site-plan.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['MEDIAHOUSE — COMPLETE WEBSITE PLAN','26 November 2026',f'{len(PAGES)} screen templates + 2 anime title-state variants + design map','', 'DESIGN ONLY. No application code or runtime changes.','', 'ANIME REVISION: One combined catalogue. Downloaded badges mark local files; Watched badges remain after completed titles have no local files. No separate discovery destination.','Title-state examples: anime-detail-unavailable.html and anime-detail-watched.html','', 'SHARED ELEMENTS']
    lines.extend('- '+s for s in SHARED)
    lines.extend(['','BOUNDARIES'])
    lines.extend('- '+s for s in BOUNDARIES)
    for i,p in enumerate(PAGES,1):
        lines.extend(['','='*72,f'{i:02d}. {p["title"]} [{p["file"]}]',p['purpose'],'Group: '+p['group'],'Access: '+p['access'],'Readiness: '+p['readiness'],'','Required elements:'])
        lines.extend(f'  {j}. {e}' for j,e in enumerate(p['elements'],1))
        lines.extend(['','States: '+ ' | '.join(p['states']),'Dialogs/behavior: '+p['dialogs']])
    (DIST/'site-plan.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def build_account_settings():
    identity=panel('Signed-in account',kv([('Username','Tom'),('Role',tag('Administrator','amber')),('Owned profiles','Tom, Guest')])+'<div class="space-top">'+btn('Choose a profile','profiles',cls='ghost')+'</div>'+field('Current password','',kind='password',disabled=True)+field('New password','',kind='password',disabled=True,hint='Disabled in this prototype. The real flow must reauthenticate and explain password requirements.')+field('Confirm new password','',kind='password',disabled=True)+check('Show passwords','Design affordance; no real credentials are collected.')+actions('Review password change','settings'))
    sessions=panel('Your login sessions',kv([('This browser',tag('Current')),('Last activity','26 Nov, 18:30 · sample'),('Other session','Living room · sample')])+'<div class="stack tight space-top">'+btn('Review other-session revocation','#review',cls='ghost')+btn('Sign out current · preview','login',cls='ghost')+btn('Review sign out all','#review',cls='ghost')+'</div><p class="space-top">For recovery, contact your local administrator. Members can manage their own sessions without opening administrator pages.</p><div class="space-top">'+link('accounts','Manage household accounts · admin →','inline-link')+'</div>')
    BODIES['account-settings']=heading('Your account & security','Manage your own login and sessions. Profile preferences stay separate.')+settings_nav('account-settings')+'<div class="two-col">'+identity+sessions+'</div>'


def build():
    DIST.mkdir(parents=True,exist_ok=True)
    build_default_theme()
    BODIES['home']=build_home()
    for key in ['anime','movies','tv']: BODIES[key]=build_library(key)
    for kind in ['anime','movie','tv']: BODIES[kind+'-detail']=build_detail(kind)
    build_access()
    build_search_sources()
    build_watch_pages()
    build_download_pages()
    build_personal_pages()
    build_setting_pages()
    build_account_settings()
    build_admin_identity_sources()
    build_admin_operations()
    build_integrations()
    build_help_states()
    missing=set(BY_KEY)-set(BODIES)
    extra=set(BODIES)-set(BY_KEY)
    assert not missing and not extra, (missing,extra)
    for p in PAGES:
        html=shell(p,BODIES[p['key']],auth=p['key'] in ['login','profiles'])
        # The unavailable-player dialog is reused off player pages too.
        if 'id="player"' not in html: html=html.replace('href="#player"','href="#main"')
        (DIST/p['file']).write_text(html,encoding='utf-8')
    for watched,filename in [(False,'anime-detail-unavailable.html'),(True,'anime-detail-watched.html')]:
        p=dict(BY_KEY['anime-detail'])
        p.update(title='Anime · watched, no local files' if watched else 'Anime · not downloaded',file=filename)
        (DIST/filename).write_text(shell(p,build_nonlocal_anime(watched)),encoding='utf-8')
    plan_html=build_plan().replace('href="#player"','href="#main"').replace('href="design-plan.html#design-plan"','href="design-plan.html"')
    (DIST/'design-plan.html').write_text(plan_html,encoding='utf-8')
    write_inventory()
    print(f'Built {len(PAGES)} page templates + design plan in {DIST}')


if __name__=='__main__':
    build()
