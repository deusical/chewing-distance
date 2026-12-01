import type { ReactElement, ReactNode, RefObject, KeyboardEventHandler } from 'react';
import { Popover } from '@base-ui/react/popover';
import { Dialog } from '@base-ui/react/dialog';
import { cx } from './Controls';

/** Anchored, collision-aware overlays with no manual window/scroll listeners. */
export function AnchoredPopover({ open, onOpenChange, trigger, children, label, initialFocus, className, matchAnchor = false }: {
  open: boolean; onOpenChange: (open: boolean) => void; trigger: ReactElement; children: ReactNode;
  label: string; initialFocus?: RefObject<HTMLElement>; className?: string; matchAnchor?: boolean;
}) {
  return <Popover.Root open={open} onOpenChange={onOpenChange}>
    <Popover.Trigger render={trigger} />
    <Popover.Portal>
      <Popover.Positioner className={cx('ui-popover-positioner', matchAnchor && 'ui-popover-match-anchor')}
        positionMethod="fixed" side="bottom" align="start" sideOffset={6} collisionPadding={8}>
        <Popover.Popup aria-label={label} initialFocus={initialFocus} className={cx('ui-popover', className)}>
          {children}
        </Popover.Popup>
      </Popover.Positioner>
    </Popover.Portal>
  </Popover.Root>;
}

/** Base UI owns focus trapping, Escape, outside dismissal and restoration. */
export function Modal({ open, onClose, label, initialFocus, finalFocus, className, children, onKeyDown }: {
  open: boolean; onClose: () => void; label: string; initialFocus?: RefObject<HTMLElement>;
  finalFocus?: RefObject<HTMLElement>;
  className?: string; children: ReactNode; onKeyDown?: KeyboardEventHandler<HTMLDivElement>;
}) {
  return <Dialog.Root open={open} onOpenChange={next => { if (!next) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Backdrop className="ui-dialog-backdrop" />
      <Dialog.Popup className={cx('ui-dialog', className)} aria-label={label} aria-modal="true" initialFocus={initialFocus} finalFocus={finalFocus} onKeyDown={onKeyDown}>
        {children}
      </Dialog.Popup>
    </Dialog.Portal>
  </Dialog.Root>;
}
export const ModalClose = Dialog.Close;
