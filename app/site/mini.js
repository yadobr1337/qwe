const $=q=>document.querySelector(q),view=$('#view'),nav=$('nav'),dlg=$('dialog');
const icons={
 home:'M3 10 12 3 21 10V21H15V14H9V21H3Z',
 plans:'M3 5H21V19H3Z M3 10H21 M7 15H11',
 devices:'M12 17H4Q2 17 2 15V6Q2 4 4 4H17Q19 4 19 6V7M7 21H12M10 17V21M15 10H22V21H15Z M18 18H19',
 account:'M5 21V19C5 12 19 12 19 19V21M16 7A4 4 0 1 1 8 7A4 4 0 1 1 16 7',
 refresh:'M20 5V11H14M4 19V13H10 M20 11A8 8 0 0 0 5 7 M4 13A8 8 0 0 0 19 17',
 next:'M9 5 16 12 9 19',back:'M15 5 8 12 15 19',close:'M6 6 18 18M6 18 18 6',
 arrow:'M4 12H20M14 6 20 12 14 18',copy:'M9 9H21V21H9Z M15 5V3H3V15H5',
 check:'M4 12 9 17 20 6',clock:'M21 12A9 9 0 1 1 3 12A9 9 0 1 1 21 12M12 7V12L16 14',
 chart:'M5 20V12M12 20V4M19 20V8',help:'M21 12A9 9 0 1 1 3 12A9 9 0 1 1 21 12M9 9C9 5 16 5 15 9C15 11 12 11 12 14M12 17V17.1',
 gift:'M3 9H21V13H3Z M5 13V21H19V13 M12 9V21 M12 9C0 9 7 -4 12 9C24 9 17 -4 12 9',
 shield:'M12 2 21 6V11Q21 18 12 22Q3 18 3 11V6Z M8 12 11 15 16 9',
 qr:'M3 3H9V9H3ZM15 3H21V9H15ZM3 15H9V21H3ZM15 15H17V17H15ZM21 15V21H16',
 plus:'M4 12H20M12 4V20',book:'M12 6Q7 3 2 5V19Q7 17 12 20Q17 17 22 19V5Q17 3 12 6V20',
 remove:'M4 7H20M9 7V4H15V7M6 7 7 21H17L18 7M10 11V17M14 11V17'
};
const icon=k=>'<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+icons[k]+'"/></svg>';
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const button=(a,title,k='',style='primary')=>'<button class="btn '+style+'" data-act="'+esc(a)+'">'+esc(title)+(k?icon(k):'')+'</button>';
const row=(a,k,title,hint='',end='next')=>'<button class="item" data-act="'+esc(a)+'"><span class="circle">'+icon(k)+'</span><span><b>'+esc(title)+'</b>'+(hint?'<small>'+esc(hint)+'</small>':'')+'</span>'+icon(end)+'</button>';
const empty=(k,title,hint,extra='')=>'<section class="empty"><div class="circle">'+icon(k)+'</div><h2>'+esc(title)+'</h2><p>'+esc(hint)+'</p>'+extra+'</section>';
const tabs={home:'Главная',plans:'Тарифы',devices:'Устройства',account:'Аккаунт'};
const forms=(v,words)=>v+' '+words[new Intl.PluralRules('ru').select(v)] ;
const days=v=>forms(v,{one:'день',few:'дня',many:'дней'}),hours=v=>forms(v,{one:'час',few:'часа',many:'часов'});
const places=v=>forms(v,{one:'устройство',few:'устройства',many:'устройств'});
const span=h=>h%24?hours(h):days(h/24);
const date=d=>new Date(d).toLocaleDateString('ru-RU',{day:'numeric',month:'long',year:'numeric',timeZone:'Europe/Moscow'}).replace(/ г\.$/,'');
let data,token='',tab=new URLSearchParams(location.search).get('tab')==='plans'?'plans':'home',selected=0,busy=false,timer;
const launch=new URLSearchParams(location.hash.slice(1)).get('tgWebAppData')||window.Telegram?.WebApp?.initData;
const tg=()=>window.Telegram?.WebApp;
function setup(){
 const app=tg();if(!app)return;
 app.ready();app.expand();
 if(app.isVersionAtLeast('6.1')){app.setHeaderColor('#070e20');app.setBackgroundColor('#070e20');app.BackButton.onClick(back);updateBack()}
}
function updateBack(){
 const b=tg()?.BackButton;if(!b)return;
 if(dlg.open||tab!=='home')b.show();else b.hide();
}
function back(){if(dlg.open)dlg.close();else navigate('home')}
function modal(title,body){
 dlg.innerHTML='<button data-act="close" class="close" aria-label="Закрыть">'+icon('close')+'</button><div class="stack"><h2 id="modal-title">'+esc(title)+'</h2>'+body+'</div>';
 if(!dlg.open)dlg.showModal();updateBack();
}
dlg.onclose=updateBack;
function toast(text){
 const box=$('#toast');box.textContent=text;box.hidden=false;clearTimeout(timer);timer=setTimeout(()=>box.hidden=true,3200)
}
async function request(path,body){
 const res=await fetch('/mini/'+path,{method:body?'POST':'GET',credentials:'omit',cache:'no-store',
 headers:{'Content-Type':'application/json',...(token?{Authorization:'Bearer '+token}:{})},body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(25000)});
 const obj=await res.json().catch(()=>({}));
 if(!res.ok){
  const err=new Error(typeof obj.detail==='string'?obj.detail:'Не удалось получить данные. Повторите позже.');
  err.status=res.status;throw err;
 }
 return obj;
}
function fallback(msg){
 dlg.close();nav.hidden=true;$('#refresh').hidden=true;$('#name').textContent='';data=null;
 view.innerHTML=empty('shield','Личный кабинет',msg,'<a class="btn primary" href="https://t.me/the1vpnRU_bot?start=mini">Открыть 1VPN в Telegram</a>')
}
function failure(e){
 const msg=e.status?e.message:'Сервис не ответил. Проверьте соединение и повторите.';
 if(e.status===401||e.status===403){fallback(msg);return}
 if(!data)view.innerHTML=empty('refresh','Не удалось загрузить',msg,button('refresh','Повторить'));
 else modal('Не удалось выполнить действие','<p>'+esc(msg)+'</p>'+button('refresh','Обновить кабинет'));
}
async function refresh(){
 if(!launch){fallback('Откройте «Войти в веб-версию» в меню бота. Telegram автоматически подтвердит ваш аккаунт.');return}
 if(!token){
  const key='1vpn.mini.'+new URLSearchParams(launch).get('hash');
  try{token=sessionStorage.getItem(key)||''}catch{}
  if(!token){
   token=(await request('login',{data:launch})).token;
   try{sessionStorage.setItem(key,token)}catch{}
  }
 }
 data=await request('account');
 if(!data.plans.some(p=>p.id===selected))selected=data.plans[0]?.id;
 $('#name').textContent=data.username?'@'+data.username:'ID '+data.uid;
 $('#refresh').hidden=false;nav.hidden=false;render();
}
function navigate(name){$('#toast').hidden=true;tab=name;render();window.scrollTo(0,0)}
function render(){
 releaseWidget();
 nav.innerHTML=Object.entries(tabs).map(([k,v])=>'<button data-act="'+k+'" '+(tab===k?'aria-current="page"':'')+'>'+icon(k)+v+'</button>').join('');
 view.innerHTML=({home,plans,devices,account})[tab]();
 updateBack();
}
function trialButton(){return button('trial','Активировать на '+span(data.hours),'gift','mint')}
function hero(){
 const a=data, h=Math.max(0,Math.floor((new Date(a.until)-Date.now())/3600000));
 let top,title,hint,action;
 if(a.active){
  top='<div class="badge '+(h<=72?'warn':'')+'">'+(a.trial?'Пробный доступ':'Подписка активна')+'</div>';
  title=h<1?'Меньше часа':h<24?hours(h):days(Math.floor(h/24));
  hint='До '+date(a.until);action=button('connect','Подключиться','arrow');
 }else if(a.hours){
  top='<div class="badge">Доступно бесплатно</div>';title='Пробный доступ';
  hint='1 устройство · Без карты и автопродления';action=trialButton();
 }else{
  top='<div class="kicker">Подписка</div>';title=a.status==='EXPIRED'?'Срок истёк':a.status==='LIMITED'?'Лимит исчерпан':'Нет активной подписки';
  hint=a.status?'Проверьте доступные тарифы':'Подключите VPN для своих устройств';
  action=button('plans','Тарифы','arrow');
 }
 return '<section class="hero"><svg class="art" viewBox="0 0 192 178" aria-hidden="true"><use href="#art"/></svg>'+top+'<h1>'+title+'</h1><p>'+esc(hint)+'</p>'+action+'</section>'
}
function home(){
 const a=data, gb=a.traffic/1073741824;
 const used=a.traffic?gb<.01?'< 0,01 ГБ':gb.toLocaleString('ru-RU',{maximumFractionDigits:2})+' ГБ':'Не использован';
 return hero()+(a.active?'<div class="stats"><button class="tile card" data-act="devices">'+icon('devices')+'<small>Устройства</small><b>'+a.devices.length+' из '+(a.limit||'∞')+'</b></button><div class="tile card">'+icon('chart')+'<small>Трафик</small><b class="'+(a.traffic?'':'zero')+'">'+esc(used)+'</b></div></div>':a.hours?'<section class="row"><span class="circle">'+icon('shield')+'</span><div><h2>Подписка</h2><p>Пока нет активной подписки</p></div></section>':'')+
 '<section class="list">'+(a.active?row('copy','copy','Скопировать ссылку')+row('qr','qr','QR-код подписки'):'')+row('guide','book','Как подключить VPN','Инструкция для Happ')+row('history','clock','История покупок')+'</section>'+ (a.demo?'<p class="small">Тестовый режим · списаний нет</p>':'')
}
function promoBlock(){
 const p=data.promo;
 return '<section class="stack"><h2>Промокод</h2>'+(p?'<p>'+esc(p.code)+' · −'+p.pct+'% на следующую подписку</p>'+button('dropPromo','Убрать промокод','','secondary'):button('promo','Ввести промокод','gift','secondary'))+'</section>'
}
function rub(n){return (n/100).toLocaleString('ru-RU',{maximumFractionDigits:2})+' ₽'}
function waitHint(){
 if(!data.pending_until)return '';
 const until=new Date(data.pending_until).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
 return 'Заказ зарезервирован до '+until+'. Если оплату не завершили, после этого времени проверьте статус. После отмены заказа можно выбрать СБП. Если деньги списаны, повторно не платите.';
}
function plans(){
 const a=data,price=n=>a.widget?rub(n):n+' ⭐';
 const list=a.plans.map(p=>'<button class="plan" data-act="plan:'+p.id+'" aria-pressed="'+(selected===p.id)+'"><span><b>'+esc(p.term)+'</b><small>'+places(p.devices)+'</small></span><strong>'+(p.original>p.amount?'<s>'+price(p.original)+'</s> ':'')+price(p.amount)+'</strong>'+(selected===p.id?icon('check'):'')+'</button>').join('');
 const trial=a.hours?'<section class="stack"><h2>Пробный доступ</h2><p>Однократно · 1 устройство</p>'+trialButton()+'</section>':'';
 let pay='';
 if(a.pending)pay=button('resumePay','Продолжить оплату','arrow')+(a.pending_until?'<p class="tag">'+esc(waitHint())+'</p>':'');
 else if(a.paused||a.demo||!a.plans.length)pay='<p class="tag">'+(a.demo?'Тестовый режим · списаний нет.':'Платные тарифы сейчас недоступны.')+'</p>';
 else if(a.widget)pay=(a.receipts?'<input id="receipt" type="email" placeholder="Email для чека" aria-label="Email для чека" maxlength="254">':'')+'<section class="stack"><h2>ЮKassa</h2>'+(a.methods.includes('sbp')?button('reviewPay:sbp','Оплатить через СБП','arrow'):'')+(a.methods.includes('bank_card')?button('reviewPay:bank_card','Оплатить картой','plans','secondary'):'')+'<p class="tag">Разовый платёж без автосписаний</p></section>';
 else pay=button('purchase','Продолжить в Telegram','arrow');
 return '<h1>Тарифы</h1>'+(a.pending?'':list+promoBlock())+pay+trial;
}
var checkoutWidget,reviewNonce,widgetLoader,sbpUrl;
function releaseWidget(){
 sbpUrl=null;
 if(checkoutWidget){checkoutWidget.destroy();checkoutWidget=null}
}
function loadWidget(){
 if(window.YooMoneyCheckoutWidget)return Promise.resolve();
 if(!widgetLoader)widgetLoader=new Promise((resolve,reject)=>{
  const script=document.createElement('script');
  script.src='https://yookassa.ru/checkout-widget/v1/checkout-widget.js';
  script.onload=resolve;script.onerror=()=>{widgetLoader=null;reject(new Error('ЮKassa'))};
  document.head.appendChild(script);
 });
 return widgetLoader;
}
async function reviewPay(method){
 const r=await request('review',{method,tariff:selected,email:$('#receipt')?.value.trim()||''});
 reviewNonce=r.nonce;
 const plan=data.plans.find(p=>p.id===selected);
 const change=plan.amount!==r.amount||plan.devices!==r.devices?'<p>Расчёт обновлён. Проверьте сумму и лимит устройств.</p>':'';
 modal('Проверьте заказ',change+(r.method==='sbp'?'<p>СБП · Выберите банк на странице ЮKassa в браузере.</p>':'<p>Банковская карта · ЮKassa</p>')+'<p>'+(r.renewal?'Продление':'Подключение')+' · '+esc(r.term)+'<br>'+places(r.devices)+' · '+esc(r.traffic)+(r.promo?'<br>Промокод · '+esc(r.promo):'')+'</p><h2>'+rub(r.amount)+'</h2><p>Разовый платёж. После подтверждения оплаты доступ обновится автоматически.</p><label><input id="agree" type="checkbox"> Принимаю условия заказа и подтверждаю сумму</label>'+button('payNow','Оплатить '+rub(r.amount),'arrow'));
}
async function paymentScreen(r,verify=false){
 dlg.close();releaseWidget();
 if(r.status!=='pending'){
  data.pending=null;
  await refresh();
  if(r.status==='paid'){navigate('home');modal('Оплата получена','<p>Проверьте подписку через минуту.</p>'+button('refresh','Обновить'))}
  else modal('Платёж не завершён','<p>Проверьте историю платежей перед повторной оплатой.</p>'+button('history','История'));
  return;
 }
 data.pending=r.id;
 view.innerHTML='<h1>Оплата · '+rub(r.amount)+'</h1><div id="yoo"></div><p class="tag" id="payNote">Загружаем ЮKassa…</p>'+button('verifyPay','Проверить оплату','','secondary');
 window.scrollTo(0,0);
 const box=$('#yoo'),note=$('#payNote');
 if(r.method==='sbp'){
  sbpUrl=r.sbp_url;
  if(!sbpUrl){note.textContent='Ссылка СБП недоступна. Проверьте статус платежа через минуту.';return}
  box.removeAttribute('id');box.className='stack';
  box.innerHTML=button('openSbp','Выбрать банк','arrow')+button('copySbp','Скопировать ссылку','copy','secondary');
  note.textContent=(verify?'Банк ещё не подтвердил платёж. Если деньги списаны, повторно платить не нужно. ':'')+'Если банк не открывается, скопируйте ссылку и вставьте её в Safari или Chrome. После оплаты вернитесь сюда и проверьте статус.';
  return;
 }
 if(verify||!r.confirmation_token){
  note.textContent=waitHint()||'Подтверждения пока нет. Проверьте статус через минуту. Если время оплаты истекло, заказ отменится автоматически.';
  if(r.confirmation_token)box.innerHTML=button('resumePay','Вернуться к оплате');
  return;
 }
 try{
  await loadWidget();
  if(!box.isConnected)return;
  checkoutWidget=new window.YooMoneyCheckoutWidget({confirmation_token:r.confirmation_token,error_callback:()=>{note.textContent='Не удалось открыть форму. Проверьте статус заказа.'}});
  checkoutWidget.on('complete',()=>{if(box.isConnected)run('verifyPay')});
  note.textContent=waitHint()||'Подтвердите оплату в банке, если потребуется.';
  await checkoutWidget.render('yoo');
 }catch{note.textContent='Форма ЮKassa недоступна. Закройте и снова откройте «Тарифы».'}
}
function devices(){
 const a=data,n=a.devices.length,full=a.limit&&n>=a.limit;
 return '<h1>Устройства</h1>'+(a.active?'<section class="stack"><div class="between"><b>Подключено</b><strong>'+n+' из '+(a.limit||'∞')+'</strong></div>'+(a.limit?'<progress max="'+a.limit+'" value="'+n+'"></progress>':'')+'</section>':'')+
 (n?'<section class="list">'+a.devices.map((d,i)=>row('remove:'+i,'devices',d.name,[d.platform,d.version].filter(Boolean).join(' · ')||'Отвязать устройство','remove')).join('')+'</section>':empty('devices','Нет устройств',a.active?'После подключения в Happ устройство появится здесь автоматически.':'Для подключения нужна активная подписка.'))+
 (a.active?full?(a.slot?button('slot','Увеличить лимит','plus'):'<p>Лимит исчерпан. Отвяжите одно из устройств, чтобы подключить другое.</p>'):button('connect',n?'Добавить устройство':'Подключиться','plus'):a.hours?trialButton():button('plans','К тарифам'))+
 (n?'<p class="tag">Удалите подписку в клиенте на старом устройстве, иначе оно может появиться снова.</p>':'')
}
function account(){
 return '<h1>Аккаунт</h1><section class="row"><span class="circle">'+icon('account')+'</span><div><h2>'+esc(data.username?'@'+data.username:'Telegram')+'</h2><p>ID '+esc(data.uid)+'</p></div></section><section class="list">'+row('promo','gift','Промокод')+row('history','clock','История покупок')+row('guide','book','Инструкция')+row('support','help','Помощь')+(data.links.test_url?row('test_url','book','Условия тестирования'):'')+(data.links.privacy_url?row('privacy_url','shield','Конфиденциальность'):'')+(data.links.offer_url?row('offer_url','book','Условия'):'')+'</section>'+button('exit','Вернуться в бот','','secondary')
}
function openLink(url){
 if(tg()&&url.startsWith('https://t.me/'))tg().openTelegramLink(url);
 else if(tg())tg().openLink(url);
 else window.location.href=url;
}
function start(payload){openLink('https://t.me/'+data.bot+'?start='+payload)}
function connect(){
 if(!data.url)return modal('Подключение','<p>Ссылка пока недоступна. Обновите кабинет через минуту.</p>'+button('refresh','Обновить'));
 modal('Подключение к Happ','<p>Скопируйте ссылку. В Happ нажмите «+» и добавьте подписку из буфера обмена.</p>'+button('copy','Скопировать ссылку','copy')+button('qr','Показать QR-код','qr','secondary')+'<p class="small">Не передавайте ссылку и QR-код другим.</p>')
}
async function handle(act){
 const [a,id]=act.split(':');
 if(a==='close'){dlg.close();return}
 if(a==='refresh'){dlg.close();await refresh();return}
 if(!data)return;
 if(Object.prototype.hasOwnProperty.call(tabs,a)){dlg.close();navigate(a);return}
 if(a==='trial')return modal('Пробный доступ','<p>Бесплатно на '+span(data.hours)+' для одного устройства. Активировать можно один раз. Автопродления нет.</p>'+button('activate','Активировать бесплатно','gift','mint')+button('close','Отмена','','secondary'));
 if(a==='activate'||a==='unlink'){
  await request(a==='activate'?'trial':'unlink/'+data.devices[id].key,{});
  dlg.close();await refresh();navigate(a==='activate'?'home':'devices');toast(a==='activate'?'Пробный доступ активирован':'Устройство отвязано');return;
 }
 if(a==='remove')return modal('Отвязать '+data.devices[id].name+'?','<p>Освободится одно место. Чтобы устройство не подключилось снова, удалите на нём подписку.</p>'+button('unlink:'+id,'Отвязать','remove','red')+button('close','Отмена','','secondary'));
 if(a==='promo')return modal('Промокод','<p>Один раз на аккаунт. На отдельную покупку устройств скидка не действует.</p><input class="promoCode" aria-label="Промокод" maxlength="24" placeholder="Введите код" autocomplete="off">'+button('setPromo','Применить')+(data.promo?button('dropPromo','Убрать '+esc(data.promo.code),'','secondary'):''));
 if(a==='setPromo'||a==='dropPromo'){
 const code=a==='dropPromo'?'':dlg.querySelector('.promoCode').value.trim();
 if(a==='setPromo'&&!code)return toast('Введите промокод');
 await request('promo',{code});dlg.close();await refresh();navigate('plans');toast(code?'Промокод применён':'Промокод убран');return;
 }
 if(a==='plan'){selected=Number(id);render();return}
 if(a==='reviewPay')return reviewPay(id);
 if(a==='openSbp'&&sbpUrl)return openLink(sbpUrl);
 if(a==='copySbp'&&sbpUrl){
  try{await navigator.clipboard.writeText(sbpUrl);toast('Ссылка скопирована')}
  catch{modal('Ссылка СБП','<p>Скопируйте ссылку и откройте её в Safari или Chrome.</p><input readonly aria-label="Ссылка СБП" value="'+esc(sbpUrl)+'">');$('dialog input').select()}
  return
 }
 if(a==='payNow'){
  if(!$('#agree')?.checked)return toast('Подтвердите условия заказа');
  return paymentScreen(await request('pay',{nonce:reviewNonce,accept:true}));
 }
 if((a==='resumePay'||a==='verifyPay')&&data.pending)return paymentScreen(await request('payment/'+data.pending,{}),a==='verifyPay');
 if(a==='purchase'&&!data.demo)return start('mini_plan_'+selected);
 if(a==='slot'&&data.slot)return start('mini_slot');
 if(a==='connect')return connect();
 if(a==='copy'&&data.url){
  try{await navigator.clipboard.writeText(data.url);dlg.close();toast('Ссылка скопирована')}
  catch{modal('Ссылка подписки','<p>Выделите ссылку и нажмите «Скопировать». Не передавайте её другим.</p><input readonly aria-label="Ссылка подписки" value="'+esc(data.url)+'">');$('dialog input').select()}
  return
 }
 if(a==='qr'){
  const img=await request('qr');
  return modal('QR-код подписки','<img alt="QR-код" src="data:image/png;base64,'+img.image+'"><p>Отсканируйте код в Happ на своём устройстве. Не передавайте код другим.</p>')
 }
 if(a==='guide')return modal('Выберите устройство','<div class="list">'+Object.entries({ios:'iPhone и iPad',android:'Android',windows:'Windows',macos:'macOS'}).map(([k,v])=>row('how:'+k,'devices',v)).join('')+'</div>');
 if(a==='how'){
  const target={ios:'iPhone и iPad',android:'Android',windows:'Windows',macos:'macOS'}[id];
  return modal('Happ · '+target,'<ol><li>Установите Happ на '+target+'.</li><li>Скопируйте ссылку подписки и добавьте её в Happ через «+».</li><li>Выберите страну с пометкой TLS и включите VPN.</li></ol>'+(data.links[id]?button(id,'Инструкция для '+target,'book','secondary'):'')+(data.active?button('connect','Подключиться'):button('plans','К тарифам')))
 }
 if(a==='history'){
  const page=Number(id||0),result=await request('history?page='+page);
  return modal('История покупок',(result.items.map(o=>'<article><b>'+esc(o.summary)+'</b><details><summary class="small">Номер для поддержки</summary><code>'+esc(o.id)+'</code></details></article>').join('')||'<p>Покупок пока нет.</p>')+(page?button('history:'+(page-1),'Назад','back','secondary'):'')+(result.more?button('history:'+(page+1),'Дальше','next'):''))
 }
 if(data.links[a])return openLink(data.links[a]);
 if(a==='support')return modal('Помощь','<p>Обновите подписку в Happ и выберите подключение с пометкой TLS. Если лимит устройств исчерпан, отвяжите старое устройство.</p>'+button('guide','Инструкция','book')+button('devices','Устройства','devices','secondary'));
 if(a==='exit'){if(tg())tg().close();else start('mini')}
}
async function run(action){
 if(busy)return;
 busy=true;document.body.setAttribute('aria-busy','true');
 const btn=document.activeElement;
 if(btn?.tagName==='BUTTON')btn.disabled=true;
 try{await handle(action)}catch(e){failure(e)}
 finally{if(btn?.tagName==='BUTTON')btn.disabled=false;busy=false;document.body.removeAttribute('aria-busy')}
}
document.addEventListener('click',e=>{const el=e.target.closest('[data-act]');if(el)run(el.dataset.act)});
$('#refresh').innerHTML=icon('refresh');
if(tg())setup();else window.addEventListener('load',setup,{once:true});
run('refresh');
