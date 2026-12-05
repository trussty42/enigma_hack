import React, { useEffect } from 'react';

// Уведомление сверху экрана, как пуш на телефоне: «пришло SMS с кодом».
// Код приложение НЕ читает (GET /sms — только для человека): нажатие открывает телефон абонента на стенде,
// человек сам смотрит код и вводит его в окне подтверждения.
export default function SmsNotice({ href, onClose, timeout = 8000 }) {
  useEffect(() => {
    const t = setTimeout(onClose, timeout);
    return () => clearTimeout(t);
  }, [onClose, timeout]);

  return (
    <a className="sms-notice" href={href} target="_blank" rel="noopener noreferrer" role="alert"
      onClick={(e) => { e.stopPropagation(); onClose(); }}>
      <div className="sms-notice-ic">SMS</div>
      <div className="sms-notice-body">
        <div className="sms-notice-top"><span>Сообщения</span><span>сейчас</span></div>
        <div className="sms-notice-tt">Мотив</div>
        <div className="sms-notice-tx">Код подтверждения отправлен на ваш номер. Нажмите, чтобы открыть SMS.</div>
      </div>
    </a>
  );
}
