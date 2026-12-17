"""Create a portable, network-free inspection page beside local scan files."""
import json
from pathlib import Path


def write_review(folder, records):
    path = Path(folder) / "review.html"
    # Only JSON data enters the template. Avoid interpreting OCR as markup,
    # including script closing tags hidden inside a page.
    data = json.dumps(records, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    path.write_text(TEMPLATE.replace("__PAGES__", data), encoding="utf-8")
    return path


TEMPLATE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Manga OCR review</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f5ef;color:#182724;font:15px system-ui}
header{display:flex;align-items:center;gap:12px;padding:14px 20px;background:#182724;color:white;flex-wrap:wrap}
strong{font-size:18px;margin-right:auto}select,button{background:white;color:#16332c;font:inherit;border:1px solid #d5dcd9;border-radius:6px;padding:7px;cursor:pointer}
main{display:grid;grid-template-columns:58% 42%;height:calc(100vh - 68px)}
#art{display:grid;place-items:center;overflow:auto;background:#dfe4df}
#canvas{position:relative;line-height:0;max-width:100%}img{width:auto;height:auto;max-width:100%;max-height:calc(100vh - 78px)}
#canvas button{position:absolute;line-height:1;border:2px solid #00827296;background:#0082720a;border-radius:2px;padding:0}
#canvas button span{position:absolute;top:0;right:100%;background:#006357;color:white;padding:3px;font:bold 12px system-ui}
#canvas button.active{background:#ffac2750;border-color:#ba541a}#canvas button.active span{background:#ba541a}
#canvas.zoom{max-width:none}#canvas.zoom img{max-height:none;max-width:none;width:1200px}
aside{padding:18px 22px;overflow:auto}h2{font-size:14px;margin:0 0 14px;color:#48655b}
article{border-top:1px solid #c8d4cf;padding:14px 10px;cursor:pointer;overflow-wrap:anywhere}
article.active{background:white;box-shadow:inset 4px 0 #ba541a}
small{font-weight:600;font-size:12px;color:#48655b}p{margin:7px 0;font:19px/1.8 system-ui}
ruby rt{color:#006357;font-size:.62em;font-weight:600}details{font-size:14px;color:#55645f}summary{cursor:pointer}
em{display:block;color:#9c4917;font-size:12px;font-style:normal;margin:6px 0}
@media(max-width:780px){main{display:block;height:auto}aside{overflow:visible}#art{max-height:55vh}img{max-height:55vh}}
</style>
<header><strong>Manga OCR review</strong><button id=prev aria-label="Previous page">←</button>
<select id=menu aria-label="Page"></select><button id=next aria-label="Next page">→</button>
<button id=zoom>Zoom</button><label><input type=checkbox id=issues> Flagged only</label></header>
<main><div id=art><div id=canvas></div></div><aside></aside></main>
<script>
const pages=__PAGES__
const find=s=>document.querySelector(s), menu=find('#menu'), canvas=find('#canvas'), list=find('aside')
const add=(parent,tag,value)=>{const el=document.createElement(tag);if(value!==undefined)el.textContent=value;parent.append(el);return el}
pages.forEach((p,i)=>add(menu,'option',p.name).value=i)
function highlight(i,scroll){
 document.querySelectorAll('[data-id]').forEach(e=>e.classList.toggle('active',e.dataset.id==i))
 if(scroll)document.querySelector('article.active')?.scrollIntoView({block:'nearest'})
}
function draw(){
 const p=pages[menu.selectedIndex]
 list.replaceChildren();canvas.replaceChildren();canvas.classList.remove('zoom')
 const img=add(canvas,'img');img.src=p.src;img.alt=p.name
 add(list,'h2',p.rows.filter(r=>r.text).length+' regions with text · '+p.rows.reduce((n,r)=>n+r.ruby.length,0)+' readings')
 for(const issue of p.reviews)add(list,'em',issue.issue+'  '+issue.pair.join(' / '))
 p.rows.forEach((r,i)=>{
  if(find('#issues').checked&&!r.issues.length)return
  if(!r.text&&!r.issues.length)return
  const [x,y,u,v]=r.box, button=add(canvas,'button')
  button.dataset.id=i;button.title=r.text;button.onclick=()=>highlight(i,true)
  button.style.cssText='left:'+x/100+'%;top:'+y/100+'%;width:'+(u-x)/100+'%;height:'+(v-y)/100+'%'
  add(button,'span',i+1)
  const row=add(list,'article');row.dataset.id=i;row.onclick=()=>highlight(i,false)
  add(row,'small',(i+1)+'   /   '+r.decision)
  const body=add(row,'p');body.lang='ja'
  let pos=0
  for(const a of r.ruby){body.append(r.text.slice(pos,a.start));add(add(body,'ruby',a.base),'rt',a.text);pos=a.end}
  body.append(r.text.slice(pos)||(!r.text?'No confident text':''))
  if(r.issues.length)add(row,'em',r.issues.map(v=>v.replaceAll('-',' ')).join(' · '))
  if(r.source!==r.text||r.issues.length){
   const panel=add(row,'details');add(panel,'summary','Compare readings')
   for(const [label,t] of [['Source',r.source],['Reordered',r.geometric],['Local',r.local],['Sol',r.first],['Neon',r.second]])
    if(t!=null)add(panel,'div',label+'   '+(t||'—'))
  }
 })
 list.scrollTop=0
}
function step(n){menu.selectedIndex=Math.max(0,Math.min(pages.length-1,menu.selectedIndex+n));draw()}
find('#prev').onclick=()=>step(-1);find('#next').onclick=()=>step(1)
find('#zoom').onclick=()=>canvas.classList.toggle('zoom')
menu.onchange=draw;find('#issues').onchange=draw
document.addEventListener('keydown',e=>{if(e.target===menu)return;if(e.key==='ArrowRight')step(1);if(e.key==='ArrowLeft')step(-1)})
draw()
</script></html>"""


def record(name, path, evidence):
    rows = []
    for region in evidence["regions"]:
        i = region["region"]
        row = {**region}
        for source in ("first", "second", "local"):
            values = evidence.get(source)
            if values and i < len(values):
                row[source] = values[i] if source == "local" else " / ".join(values[i]["lines"])
        rows.append(row)
    return dict(name=name, src=path, rows=rows, reviews=evidence["reviews"])
