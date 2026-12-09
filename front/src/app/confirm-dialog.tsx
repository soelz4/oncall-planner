"use client";

type ConfirmDialogProps = {
  title: string;
  description: string;
  confirmLabel: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
};

export default function ConfirmDialog({
  title,
  description,
  confirmLabel,
  busy,
  onCancel,
  onConfirm,
}: ConfirmDialogProps) {
  return (
    <div className="rejection-modal-layer" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget && !busy) onCancel();
    }}>
      <section className="rejection-modal confirm-modal" role="dialog" aria-modal="true" aria-labelledby="confirm-dialog-title" aria-describedby="confirm-dialog-description">
        <div className="rejection-modal-header">
          <div><span className="rejection-kicker">تأیید عملیات</span><h2 id="confirm-dialog-title">{title}</h2></div>
          <button className="rejection-close" type="button" aria-label="بستن" disabled={busy} onClick={onCancel}>×</button>
        </div>
        <p id="confirm-dialog-description">{description}</p>
        <div className="rejection-modal-actions">
          <button className="rejection-cancel" type="button" disabled={busy} onClick={onCancel} data-dialog-autofocus>انصراف</button>
          <button className="rejection-confirm" type="button" disabled={busy} onClick={onConfirm}>
            {busy ? "در حال انجام…" : confirmLabel}
          </button>
        </div>
      </section>
    </div>
  );
}
