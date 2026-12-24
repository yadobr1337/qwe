"use strict";
const $=s=>document.querySelector(s), view=$('#view'), dialog=$('dialog');
let user, page='overview', filter={}, timer, serial=0;
const pages={overview:'Обзор',users:'Пользователи',jobs:'Начисление дней',payments:'Платежи',tariffs:'Тарифы',promos:'Промокоды',legal:'Документы',squads:'Сквады',broadcasts:'Рассылки',settings:'Настройки',log:'Журнал'};
const paths=['M3 20V4m0 16h18M7 15l4-6 4 3 6-8','M4 20a8 7 0 0 1 16 0M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0','M4 5h16v16H4zM8 3v4m8-4v4M4 10h16m-8 3v5m-3-2.5h6','M2 5h20v14H2zM2 10h20M6 15h3','M3 4h10l9 9-9 9L3 12zM8 8h1','M3 5h18v5a2 2 0 0 0 0 4v5H3v-5a2 2 0 0 0 0-4zM9 15l6-6M9 9h1m4 6h1','M5 3h10l4 4v14H5zM9 11h6m-6 4h6','M3 4h18v6H3zM3 14h18v6H3zM6 7h1m-1 10h1','M2 10L22 3l-6 18-6-7-8-4m8 4L22 3','M3 7h5m5 0h8M3 17h10m5 0h3M8 4h5v6H8zM13 14h5v6h-5z','M5 3h14v18H5zM9 8h6m-6 4h6m-6 4h4'];
const states={active:'Активные',trial:'Пробные',blocked:'Заблокированы',expired:'Истекли',paid:'Оплачен',pending:'Ожидает',refunded:'Возврат',canceled:'Отмена',running:'Отправка',done:'Готово',draft:'Черновик',waiting:'Ожидает выдачи',void:'Отменён',planned:'Запланирован',ACTIVE:'Активна',EXPIRED:'Истекла',DISABLED:'Отключена',LIMITED:'Лимит',all:'Все',MANUAL:'Ручная выдача'};
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'","&#39;");
const state=x=>esc(Object.hasOwn(states,x)?states[x]:x);
const dt=x=>x?new Date(x).toLocaleString('ru-RU',{timeZone:'Europe/Moscow',dateStyle:'short',timeStyle:'short'})+' МСК':'—';
const section=(title,body)=>'<section><h2>'+esc(title)+'</h2>'+body+'</section>';
const grid=obj=>'<div class="grid">'+Object.entries(obj).map(([k,v])=>'<article><small>'+esc(k)+'</small><b>'+esc(v)+'</b></article>').join('')+'</div>';
const table=(cols,rows)=>rows.length?'<div class="scroll"><table><thead><tr>'+cols.split('|').map(c=>'<th>'+esc(c)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>':'<section>Записей пока нет</section>';
const input=(k,name,v='',type='text')=>'<label>'+esc(name)+'<input type="'+type+'" name="'+k+'" value="'+esc(v)+'"></label>';
const hid=(k,v)=>'<input type="hidden" name="'+k+'" value="'+esc(v)+'">';
const sel=(k,name,opts,v='')=>'<label>'+esc(name)+'<select name="'+k+'">'+Object.entries(opts).map(([a,b])=>'<option value="'+esc(a)+'" '+(String(v)===a?'selected':'')+'>'+esc(b)+'</option>').join('')+'</select></label>';
const yn=(k,n,v)=>sel(k,n,{0:'Нет',1:'Да'},Number(v));
const form=(a,body,label='Сохранить',cls='')=>'<form data-act="'+a+'">'+body+'<button class="'+cls+'">'+label+'</button></form>';
const card=u=>'<a href="#card/'+esc(u)+'">'+esc(u)+'</a>';
const log=rows=>table('Время|Администратор|Действие',rows.map(r=>[dt(r.created_at),r.uid,esc(r.action)]));
const sqopt=rows=>Object.fromEntries(rows.filter(r=>r.present).map(r=>[r.id,r.name]));
function toast(msg){clearTimeout(timer);$('#toast').textContent=msg;$('#toast').hidden=false;timer=setTimeout(()=>$('#toast').hidden=true,5000)}
async function request(url,options={}){
 const read=!options.method;
 for(let attempt=0;attempt<(read?2:1);attempt++){
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),read?12000:55000);
  try{
   const r=await fetch(url,{...options,signal:controller.signal,cache:'no-store',credentials:'same-origin'});
   if(read && attempt===0 && [502,503,504].includes(r.status))continue;
   return r;
  }catch{
   if(!read || attempt)throw Error(read?'Не удалось загрузить данные. Проверьте соединение и обновите страницу.':'Нет ответа от сервера. Проверьте результат перед повтором.');
  }finally{clearTimeout(timeout)}
 }
}
function loginPrompt(message){
 $('h1').textContent='Вход в админку';
 const url=user?.bot?'https://t.me/'+encodeURIComponent(user.bot)+'?start=admin_web':'/portal/login?admin=1';
 view.innerHTML='<section class="signin"><strong>1<span>/</span>VPN</strong><h2>'+esc(message || 'Войдите через Telegram')+'</h2><p>Откройте бота и нажмите «Открыть в браузере». Если Telegram предложит запустить бота, нажмите «Запустить».</p><a class="primary" href="'+esc(url)+'">Открыть бота</a><p>Одноразовая ссылка действует 3 минуты.</p></section>';
}
async function api(url,data){
 const r=await request(url,data?{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':user.csrf},body:JSON.stringify(data)}:{cache:'no-store'});
 if(r.status===401){location.replace('/admin');throw Error('Войдите заново')}
 const json=await r.json().catch(()=>({}));
 if(!r.ok)throw Error(typeof json.detail==='string'?json.detail:'Не удалось выполнить запрос. Попробуйте позже.');
 return json;
}
async function confirmAction(msg,bid){
 const photo=$('dialog img');photo.hidden=!bid;
 if(bid){
 photo.src='/admin/photo/'+bid;
 try{await photo.decode()}catch{throw Error('Не удалось загрузить фото. Проверьте file_id.')}
 }
 $('dialog p').textContent=msg; dialog.returnValue='';dialog.showModal();
 return new Promise(resolve=>dialog.addEventListener('close',()=>resolve(dialog.returnValue==='ok'),{once:true}));
}
$('#ok').onclick=()=>dialog.close('ok');$('#cancel').onclick=()=>dialog.close();
function squadList(rows,edit){
 const live=rows.filter(q=>q.present),free=q=>Math.max(0,q.capacity-q.used-q.reserved);
 return grid({'Общая вместимость':live.reduce((s,q)=>s+q.capacity,0),'Доступно для выдачи':live.reduce((s,q)=>s+(q.enabled?free(q):0),0)})+rows.map(q=>{
 const p=q.capacity?100*q.used/q.capacity:0;
 return section(q.name,'<small>'+esc(q.id)+' · '+(!q.present?'Отсутствует':q.enabled?'Выдача включена':'Выдача отключена')+'</small><progress class="'+(p>=100?'full':p>=90?'high':p>=80?'warn':'')+'" max="100" value="'+p+'"></progress><p>'+q.used+' из '+q.capacity+' · резервов '+q.reserved+' · свободно '+free(q)+' · '+(q.capacity?p.toFixed(1).replace('.',',')+'%':'нет лимита')+'</p>'+
 '<p>Ноды · '+(Array.isArray(q.nodes)?(q.nodes.map(n=>esc([n.name,n.country].filter(Boolean).join(' · '))).join(', ')||'нет'):'данные недоступны')+'</p>'+
 (edit&&q.present?form('squad',hid('id',q.id)+input('capacity','Лимит',q.capacity,'number')+input('priority','Приоритет',q.priority,'number')+yn('enabled','Выдача',q.enabled)):''))}).join('');
}
function overview(d){
 const s=d.stats,i=d.info,max=Math.max(...d.bars.map(b=>b.n),1);
 return form('filter',sel('status','Период · МСК',{1:'Сегодня',7:'7 дней',30:'30 дней',all:'Всё время'},filter.status),'Показать')+
 grid({'Пользователи':s['Пользователи сейчас'],'Новые за период':s['Новые за период'],'Платные активные':i.paid,'Пробные активные':i.trials,'Истекли':s['Истекли сейчас'],'Заблокированы':i.blocked,'Из пробных в оплату':i.tested?(100*i.converted/i.tested).toFixed(1)+'%':'—','Платежи':s['Успешные платежи']})+
 section('Регистрации · 14 дней','<div class="bars">'+d.bars.map(b=>'<div>'+b.n+'<svg viewBox="0 0 20 100" preserveAspectRatio="none"><rect x="1" width="18" rx="3" height="'+b.n*100/max+'" y="'+(100-b.n*100/max)+'"/></svg><span>'+b.day+'</span></div>').join('')+'</div>')+
 table('Валюта|Выручка|Возвраты|Итого',['RUB','XTR'].map(c=>[c,...['Выручка','Возвраты','После возвратов'].map(k=>esc(s[k+', '+c]))]))+
 section('Интеграции','<p>Remnawave · '+(d.rw?'настроено':'нет токена')+' · последнее обновление подписок '+dt(i.synced)+'</p><p>ЮKassa · '+(d.yoo?'ключи заданы':'нет ключей')+' · '+(d.demo?'тестовый режим':d.sales_locked?'ожидаются документы':'боевой режим')+'</p>')+
 '<h2>Сквады</h2>'+squadList(d.squads,false);
}
function orders(rows){return table('Заказ / платёж|Пользователь|Операция|Устройства|Сумма|Возврат|Создан|Статус|Сверка',rows.map(r=>[esc(r.id)+'<br>'+esc(r.payment),card(r.uid)+'<br>'+esc(r.username),r.trial?'Пробный':!r.months?'Докупка':(r.renewal?'Продление':'Покупка')+' · №'+r.months+' · '+(r.period_days?r.period_days+' дн.':r.period_months+' мес.'),r.devices,(r.amount/(r.currency==='RUB'?100:1))+' '+state(r.currency),r.refunded/(r.currency==='RUB'?100:1),dt(r.created_at),state(r.status)+'<br>'+state(r.delivery),r.payment&&r.currency==='RUB'?form('check',hid('id',r.id),'Сверить'):'—']))}
function listFilters(pay){
 return form('filter',input('q',pay?'Заказ, платёж или пользователь':'ID, имя или UUID',filter.q)+sel('status','Статус',{'':'Все',...(pay?{paid:'Оплачено',pending:'Ожидание',canceled:'Отмена',refunded:'Возврат',RUB:'Рубли',XTR:'Stars'}:{active:'Активные',blocked:'Заблокированы',expired:'Истекли',trial:'Пробные'})},filter.status)+(pay?'':sel('sort','Сортировка',{new:'По регистрации',name:'По имени',end:'По сроку'},filter.sort)),'Найти','primary');
}
function profile(d){
 const u=d.user,id=hid('uid',u.id);
 return '<a href="#users">‹ Пользователи</a>'+section((u.username?'@'+u.username:'Пользователь')+' · '+u.id,'<p>Регистрация '+dt(u.created_at)+' · '+esc(u.remote)+'</p><p>'+esc(u.squad)+' · обновлено '+dt(u.synced_at)+'</p>'+
 grid({'Статус':u.blocked?'Заблокирован':states[u.status]||'—','До':dt(u.expires_at),'Устройства':u.devices,'Трафик, ГБ':u.traffic==null?'—':(u.traffic/2**30).toFixed(2)})+
 (u.ban_sync?'<p>Ожидается синхронизация блокировки</p>':'')+(u.blocked?'<p>'+esc(u.ban_reason)+' · '+(u.ban_until?dt(u.ban_until):'бессрочно')+'</p>':'')+form('sync',id,'Сверить с панелью')+form('devices',id,'Список устройств')+'<div id="devices"></div>')+
 section('Управление подпиской',form('expiry',id+input('until','Окончание · UTC','','datetime-local'),'Изменить срок')+form('change',id+input('days','Добавить или списать дни (±)','','number'),'Применить')+form('limit',id+input('devices','Лимит устройств',u.devices||1,'number'))+form('move',id+sel('squad','Новый сквад',sqopt(d.squads),u.squad),'Перенести'))+
 section('Доступ',form(u.blocked?'unban':'ban',id+input('reason','Причина')+(u.blocked?'':input('hours','Часы · 0 бессрочно',0,'number')),u.blocked?'Разблокировать':'Заблокировать','danger')+
 '<div class="row">'+[['clear','Сбросить устройства'],['revoke','Перевыпустить ссылку'],['reset','Вернуть право на пробный период']].map(([a,l])=>form(a,id,l,'danger')).join('')+'</div>')+
 '<h2>Заказы</h2>'+orders(d.orders)+'<h2>Действия</h2>'+log(d.audit)
}

function tariff(r){
 const fields={id:'Номер',days:'Дней',months:'Месяцев',price:'Цена, коп.',stars:'Stars',devices:'Включено',max_devices:'Максимум',extra_price:'За место, коп.'};
 return section(r.id?'Тариф №'+r.id:'Добавить тариф',form('tariff',Object.entries(fields).map(([k,n])=>k==='id'&&r.id?hid(k,r.id):input(k,n,r[k]??r['period_'+k]??'','number')).join('')+yn('enabled','Продажи',r.enabled)+yn('archived','В архиве',r.archived),'Сохранить','primary'))
}
function jobs(d){
 return section('Начислить дни',form('draft',sel('audience','Получатели',{active:'Всем активным',paid:'Активные платные',trial:'Пробные',user:'Отдельный пользователь',...Object.fromEntries(Object.entries(sqopt(d.squads)).map(([k,v])=>['squad:'+k,'Сквад · '+v]))})+input('uid','ID для одного пользователя')+input('days','Дней','','number')+input('reason','Причина')+yn('send','Уведомить',false),'Предпросмотр','primary'))+
 table('Операция|Дата|Дни|Причина|Готово|Ошибки|Действия',d.jobs.map(r=>[esc(r.id),dt(r.confirmed_at),r.days,esc(r.reason),r.ok+' из '+r.n,r.failed+' '+esc(r.error||''),r.failed?form('retry',hid('job',r.id),'Повторить ошибки'):'—']))
}
function broadcasts(rows){
 return section('Новая рассылка',form('broadcast',sel('audience','Получатели',{all:'Все',active:'Активные',trial:'Пробные',expired:'Истекшие'})+input('media','Фото · file_id Telegram')+'<label>Текст<textarea name="body" required></textarea></label><label>Кнопки · по одной на строку<textarea name="buttons" placeholder="Текст | https://…"></textarea></label>','Предпросмотр','primary'))+
 table('Дата|Группа|Статус|Доставлено|Ошибки',rows.map(r=>[dt(r.created_at),state(r.audience),state(r.status),r.ok+' из '+r.n,r.errors]))
}
function yooForm(y){
 if(!y)return '';
 const state=y.ready?(y.test?'Тестовый магазин':'Магазин подключён')+' · '+esc(y.methods.join(' и ')):'Магазин не подключён';
 const note=y.demo?'Продажи выключены. Проверка ключа не включает оплату.':y.locked?'Боевой режим. Для запуска укажите ниже две разные публичные HTTPS-ссылки в полях «Оферта» и «Политика конфиденциальности» и версию оферты. Оплата откроется после сохранения последнего поля. Черновики не публикуются автоматически.':y.paused?'Продажи приостановлены в настройках.':y.review?'Боевой режим. Покупатель подтверждает условия каждого заказа в магазине. Добавьте оферту, её версию и политику конфиденциальности.':'Боевой режим. При смене данных магазина повторите проверку.';
 const fields=input('shop','Shop ID',y.shop)+'<label>Секретный ключ<input type="password" name="secret" required autocomplete="new-password" maxlength="256"></label>'+
 '<details><summary>Чеки и НДС</summary><p>Если в ЮKassa настроена отправка чеков, запросим email автоматически. Проверьте код НДС для вашей услуги.</p>'+
 yn('receipts','Всегда передавать данные для чека',y.receipts)+input('vat','Код НДС ЮKassa',y.vat,'number')+'</details>';
 return section('ЮKassa','<a href="/shop" target="_blank" rel="noopener">Магазин ↗</a><p>'+state+'</p><p>'+note+' Сохраняются способы оплаты, доступные в ЮKassa. Статус платежа проверяется автоматически.</p>'+(y.writable?form('yookassa',fields,'Проверить и сохранить','primary'):'<p>Хранилище ключей не настроено.</p>'));
}
function settings(d){
 const labels={maintenance:'Технический режим',notice:'Сообщение при техработах',paused:'Приостановить продажи',reminders:'Напоминания об окончании',devices:'Базовый лимит · 0 по тарифу',trial_enabled:'Пробный доступ',trial_hours:'Пробный период, часы',slot_stars:'Место, Stars',slot_price:'Место, коп.',offer_url:'Оферта',offer_version:'Версия оферты',support:'Поддержка',privacy_url:'Политика конфиденциальности',site_url:'Сайт',channel_url:'Канал',ios:'iOS',android:'Android',windows:'Windows',macos:'macOS',linux:'Linux',androidtv:'Android TV'};
 return yooForm(d.yoo)+section('Права доступа',Object.entries(d.roles).map(([u,r])=>form('role',hid('uid',u)+sel('role',u,{owner:'Владелец',editor:'Оператор · синхронизация, лимиты и перенос',viewer:'Только просмотр'},r))).join(''))+
 section('Параметры',Object.entries(d.cfg).map(([k,v])=>form('setting',hid('key',k)+(['paused','maintenance','trial_enabled','reminders'].includes(k)?yn('value',labels[k],v):input('value',labels[k]||'Приложение · '+labels[k.replace('_app','')],v)))).join(''))
}
function promos(rows){
 return section('Новый промокод','<p>Один раз на аккаунт при покупке или продлении подписки. Только один код на заказ. Отключение не меняет уже выставленные счета.</p>'+form('promo','<label>Код<input name="code" required pattern="[a-zA-Z0-9_\\-]{3,24}" maxlength="24" placeholder="Латиница, цифры, дефис, _"></label><label>Скидка, %<input name="pct" type="number" min="1" max="99" required></label>','Создать промокод','primary'))+
 section('Покупки со скидкой','<p>В покупках учитываются оплаченные заказы. Полные возвраты показаны отдельно.</p>'+table('Код|Скидка|Покупки|Возвраты|Статус|Действие',rows.map(r=>[esc(r.code),r.pct+'%',r.uses,r.refunds,r.enabled?'Активен':'Отключён',form('togglepromo',hid('code',r.code)+hid('enabled',r.enabled?0:1),r.enabled?'Отключить':'Включить')])));
}
function legal(d){
 return '<p>Черновики видны только владельцу. Сохранение не публикует документы. Перед публикацией проверьте реквизиты, контакты, сроки хранения и передачу данных. Условия бесплатного доступа и уведомление об обработке данных открываются в боте.</p>'+Object.entries(d).map(([k,v])=>section(k==='offer'?'Публичная оферта':'Политика обработки персональных данных',form('legal',hid('kind',k)+'<label>Черновик<textarea rows="17" name="body" required maxlength="10000">'+esc(v)+'</textarea></label>','Сохранить черновик'))).join('');
}
const render={promos,legal,overview,card:profile,jobs,broadcasts,settings,log,
 users:rows=>listFilters(false)+table('Telegram ID|Имя|Статус|Регистрация|Окончание',rows.map(r=>[card(r.id),esc(r.username),r.blocked?'Заблокирован':r.trial?'Пробная · '+state(r.status):state(r.status),dt(r.created_at),dt(r.expires_at)])),
 payments:rows=>listFilters(true)+'<a href="/admin/api/csv?'+esc(new URLSearchParams({...filter,offset:0}))+'">Выгрузить CSV ↓</a>'+orders(rows),
 squads:rows=>form('refresh','','Обновить список сквадов','primary')+'<p>Создайте сквад в Remnawave, обновите список и задайте лимит. Меньшее число означает более высокий приоритет.</p>'+squadList(rows,true),
 tariffs:rows=>'<p>Укажите срок в днях или месяцах, в другом поле оставьте 0. Пробный период настраивается в разделе «Настройки».</p>'+rows.map(tariff).join('')+tariff({days:0,months:0,stars:0,devices:1,extra_price:6000,max_devices:1000})};
async function load(){
 const id=++serial;
 try{
 const d=await api('/admin/api/'+page+'?'+new URLSearchParams(filter));
 if(id!==serial)return;
 const html=render[page](d);
 view.innerHTML=html+(['users','log','payments','promos'].includes(page)?'<footer>'+(filter.offset?'<button data-offset="-50">‹ Назад</button>':'')+(d.length===50?'<button data-offset="50">Далее ›</button>':'')+'</footer>':'');
 }catch(e){if(id===serial)view.textContent=e.message}
}
function route(){
 const [name,q]=location.hash.slice(1).split('/');
 page=Object.hasOwn(render,name)?name:'overview';filter=page==='card'?{q}:{};
 $('#menu').value=page==='card'?'users':page;
 $('h1').textContent=pages[page]||'Пользователь';
 document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+(page==='card'?'users':page)));
 view.textContent='Загрузка…';load();
}
async function start(){
 try{
 let warning='';
 if(location.hash.startsWith('#login=')){
  const key=location.hash.slice(7);
  history.replaceState(null,'','/admin');
  const response=await request('/portal/admin-link',{method:'POST',headers:{'X-1VPN-Login':'1','Content-Type':'text/plain'},body:key});
  if(!response.ok)warning=response.status===410?'Ссылка уже использована или устарела':'Запросите новую ссылку в боте';
 }
 user=await api('/portal/session');
 if(!user.uid){loginPrompt(warning);return}
 $('#logout').hidden=false;
 if(!user.admin){view.textContent='Доступ ограничен.';return}
 if(!user.verified){$('h1').textContent='Вход в админку';view.innerHTML=section('Подтвердите вход','<p>Введите 6 цифр из приложения-аутентификатора для 1VPN.</p>'+form('totp','<label>Код из приложения<input name="code" inputmode="numeric" maxlength="6" autofocus pattern="[0-9]{6}" autocomplete="one-time-code" required></label>','Войти','primary'));return}
 $('#menu').hidden=false;
 $('#menu').innerHTML=Object.entries(pages).map(([k,n])=>'<option value="'+k+'">'+n+'</option>').join('');
 $('#menu').onchange=e=>location.hash=e.target.value;
 $('nav').innerHTML=Object.entries(pages).map(([k,n],i)=>'<a href="#'+k+'"><svg viewBox="0 0 24 24"><path d="'+paths[i]+'"/></svg>'+n+'</a>').join('');
 $('#reload').hidden=false;window.onhashchange=route;route();
 }catch(e){view.textContent=e.message;$('#reload').hidden=false;$('#reload').onclick=()=>location.reload()}
}
view.onclick=e=>{if(e.target.dataset.offset){filter.offset=(filter.offset||0)+Number(e.target.dataset.offset);load()}};
view.onsubmit=async e=>{
 e.preventDefault();const f=e.target,a=f.dataset.act,d=Object.fromEntries(new FormData(f)),button=f.querySelector('button');
 if(a==='filter'){filter=d;return load()}
 button.disabled=true;
 try{
 if(a==='legal'){
 await api('/admin/api/legal',d);toast('Черновик сохранён. Публикации нет.');return
 }
 if(a==='yookassa'){
 if(!await confirmAction('Проверить данные в ЮKassa и сохранить настройки магазина?'))return;
 await api('/admin/api/yookassa',d);f.reset();toast('Данные магазина проверены и сохранены');await load();return
 }
 if(a==='devices'){
 const r=await api('/admin/api/devices',d);
 $('#devices').innerHTML=table('Модель|Платформа|Версия',r.devices.map(row=>row.map(esc)));return
 }
 if(a==='totp'){await api('/portal/totp',d);return start()}
 if(a==='draft'&&d.audience==='user')d.audience='user:'+d.uid;
 if(!['draft','broadcast','refresh','sync','check'].includes(a)&&!await confirmAction(button.textContent+'?\n'+Object.entries(d).filter(([k])=>k!=='media').map(([,v])=>v).join(' · ')))return;
 const result=await api('/admin/api/'+a,d);
 if(result.job){
 const prompt=a==='draft'?'Получателей на момент просмотра · '+result.count+'\nУведомление · '+(result.send?'да':'нет'):'Рассылка · '+states[result.audience]+'\n'+(d.media?'С фото из Telegram\n':'')+result.buttons.map(b=>b.join(' → ')).join('\n');
 if(!await confirmAction(prompt+'\n\n'+result.text,d.media?result.job:null))return;
 await api('/admin/api/'+(a==='draft'?'confirm':'send'),{job:result.job});
 }
 toast('Готово');await load();
 }catch(err){toast(err.message)}finally{button.disabled=false}
};
$('#logout').onclick=async()=>{try{await api('/portal/logout',{});location.replace('/admin')}catch(e){toast(e.message)}};
$('#reload').onclick=load;
start();
