// Only the one-time browser ticket crosses the Telegram/browser boundary.
(async function () {
  const ticket = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  const status = document.querySelector('[role=status]');
  if (/^[a-f0-9]{64}$/.test(ticket)) {
    const deadline = Date.now() + 32000;
    while (Date.now() < deadline) {
      try {
        const res = await fetch('/mini/continue', {
          method: 'POST', credentials: 'omit', cache: 'no-store',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({ticket}), signal: AbortSignal.timeout(6000)
        });
        if (res.ok) {
          const result = await res.json();
          if (result.ready) {
            if (result.url) {
              const url = new URL(result.url);
              if (['https://yoomoney.ru', 'https://yookassa.ru'].includes(url.origin)) {
                location.replace(url.href);
                return;
              }
            }
            break;
          }
        }
      } catch {
        status.textContent = 'Ждём ответ сервера…';
      }
      await new Promise(resolve => setTimeout(resolve, 900));
    }
  }
  status.textContent = 'Вернитесь в 1VPN и проверьте статус заказа. Если деньги уже списаны, повторно платить не нужно.';
})();
