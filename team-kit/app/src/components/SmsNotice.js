import React, { useEffect, useState } from 'react';

// Уведомление сверху экрана, как пуш на телефоне: «пришло SMS с кодом».
// Есть код — нажатие копирует его в буфер, человек сам вставляет код в окно подтверждения.
// Кода нет (стенд не ответил) — нажатие открывает телефон абонента на стенде.
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(area);
    return ok;
  }
}

export default function SmsNotice({ code, href, onClose, timeout = 15000 }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const t = setTimeout(onClose, copied ? 1500 : timeout);
    return () => clearTimeout(t);
  }, [onClose, timeout, copied, code]);

  const body = (
    <>
      <div className="sms-notice-ic">SMS</div>
      <div className="sms-notice-body">
        <div className="sms-notice-top"><span>Сообщения</span><span>сейчас</span></div>
        <div className="sms-notice-tt">Мотив</div>
        <div className="sms-notice-tx">
          {copied ? 'Код скопирован — вставьте его в поле.'
            : code ? <>Код подтверждения: <b className="sms-notice-code">{code}</b>. Нажмите, чтобы скопировать.</>
              : 'Код подтверждения отправлен на ваш номер. Нажмите, чтобы открыть SMS.'}
        </div>
      </div>
    </>
  );

  if (code) {
    return (
      <button type="button" className="sms-notice" role="alert"
        onClick={async (e) => { e.stopPropagation(); setCopied(await copyText(code)); }}>
        {body}
      </button>
    );
  }
  return (
    <a className="sms-notice" href={href} target="_blank" rel="noopener noreferrer" role="alert"
      onClick={(e) => { e.stopPropagation(); onClose(); }}>
      {body}
    </a>
  );
}
