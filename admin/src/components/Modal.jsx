import { useEffect, useId, useRef, useState } from 'react';

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export default function Modal({ title, onClose, children, footer, size, onBack, backLabel }) {
  const className = size ? `modal modal-${size}` : 'modal';
  const titleId = useId();
  const box = useRef(null);
  const [nudge, setNudge] = useState(false);

  useEffect(() => {
    const previous = document.activeElement;
    const node = box.current;

    if (node && !node.contains(document.activeElement)) node.focus({ preventScroll: true });
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
      if (previous && typeof previous.focus === 'function' && document.contains(previous)) previous.focus({ preventScroll: true });
    };
  }, []);

  function keepFocusInside(e) {
    if (e.key !== 'Tab' || !box.current) return;
    const items = [...box.current.querySelectorAll(FOCUSABLE)];
    if (items.length === 0) { e.preventDefault(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  function outsideClick(e) {
    if (e.target !== e.currentTarget) return;

    setNudge(false);
    requestAnimationFrame(() => setNudge(true));
  }

  return (
    <div className="modal-overlay" onMouseDown={outsideClick} data-testid="modal-overlay">
      <div
        ref={box}
        className={`${className}${nudge ? ' modal-nudge' : ''}`}
        onAnimationEnd={(e) => { if (e.target === e.currentTarget) setNudge(false); }}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={keepFocusInside}
      >
        <div className="modal-header">
          {onBack && (
            <button
              type="button"
              className="modal-back"
              onClick={onBack}
              aria-label={backLabel ? `Voltar para ${backLabel}` : 'Voltar'}
              title={backLabel ? `Voltar para ${backLabel}` : 'Voltar'}
              data-testid="modal-back"
            >
              &#8592;
            </button>
          )}
          <h2 id={titleId}>{title}</h2>
          <button type="button" className="modal-close" onClick={onClose} aria-label="Fechar" title="Fechar">&times;</button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}
