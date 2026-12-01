import { useLayoutEffect, useRef } from 'react';

type Options = {
  onEscape: () => void;
  canClose?: boolean;
  initialFocus?: string;
};

const focusableSelector =
  'a[href], button, input:not([type="hidden"]), select, textarea, iframe, [tabindex]:not([tabindex="-1"])';

export function useModalLifecycle({ onEscape, canClose = true, initialFocus }: Options) {
  const dialogRef = useRef<HTMLElement>(null);
  const onEscapeRef = useRef(onEscape);
  const canCloseRef = useRef(canClose);

  useLayoutEffect(() => {
    onEscapeRef.current = onEscape;
    canCloseRef.current = canClose;
  }, [canClose, onEscape]);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const opener = document.activeElement;
    const focusable = () =>
      Array.from(dialog.querySelectorAll<HTMLElement>(focusableSelector)).filter(
        (element) =>
          !element.matches(':disabled') && !element.closest('[hidden], [aria-hidden="true"]') && element.tabIndex >= 0,
      );
    const initial = initialFocus ? dialog.querySelector<HTMLElement>(initialFocus) : null;
    (initial && !initial.matches(':disabled') ? initial : (focusable()[0] ?? dialog)).focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && canCloseRef.current) {
        event.preventDefault();
        onEscapeRef.current();
        return;
      }
      if (event.key !== 'Tab') return;
      const items = focusable();
      if (!items.length) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const index = items.indexOf(document.activeElement as HTMLElement);
      if (event.shiftKey && index <= 0) {
        event.preventDefault();
        items.at(-1)?.focus();
      } else if (!event.shiftKey && (index === -1 || index === items.length - 1)) {
        event.preventDefault();
        items[0].focus();
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, [initialFocus]);

  return dialogRef;
}
