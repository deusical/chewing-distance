import { forwardRef, useLayoutEffect, useRef, type ButtonHTMLAttributes, type HTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from 'react';
import { Toggle } from '@base-ui/react/toggle';
import { ToggleGroup } from '@base-ui/react/toggle-group';

export const cx = (...classes: (string | false | null | undefined)[]) => classes.filter(Boolean).join(' ');

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'outlined' | 'quiet';
  iconOnly?: boolean;
}

/** Native actions retain native form and keyboard semantics. */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'outlined', iconOnly = false, className, type = 'button', ...props }, ref,
) {
  return <button {...props} ref={ref} type={type}
    className={cx('ui-button', variant === 'quiet' ? 'workspace-action' : 'btn-sm', iconOnly && 'icon-action', className)} />;
});

export const IconButton = forwardRef<HTMLButtonElement, Omit<ButtonProps, 'iconOnly'> & { label: string }>(
  function IconButton({ label, title = label, variant = 'quiet', ...props }, ref) {
    return <Button {...props} ref={ref} title={title} aria-label={label} variant={variant} iconOnly />;
  },
);

export const Select = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  function Select({ className, ...props }, ref) {
    return <select {...props} ref={ref} className={cx('select-input', className)} />;
  },
);

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className, ...props }, ref) {
    return <input {...props} ref={ref} className={cx('select-input', className)} />;
  },
);

/** A select or input that names itself: the label sits inside the box, before
 *  the value, so a small caption never floats beside a tall control. The
 *  control still fills the box, so a click anywhere opens or focuses it. */
export function Field({ label, children, className }: { label: ReactNode; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLLabelElement>(null);
  useLayoutEffect(() => {
    const box = ref.current;
    const key = box?.firstElementChild as HTMLElement | null;
    if (!box || !key) return;
    // The control's left padding clears the label; track it while hidden panels open.
    const sync = () => box.style.setProperty('--field-key-w', `${Math.ceil(key.getBoundingClientRect().width)}px`);
    sync();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(sync);
    observer.observe(key);
    return () => observer.disconnect();
  }, []);
  return <label ref={ref} className={cx('query-field', className)}><span className="query-field-key">{label}</span>{children}</label>;
}

/** A short set of choices with a visible name, e.g. From: Boundary | Main point. */
export function LabeledSwitch<T extends string>({ label, ariaLabel, value, options, onChange, className }: {
  label: ReactNode; ariaLabel: string; value: T; options: readonly SegmentOption<T>[]; onChange: (value: T) => void; className?: string;
}) {
  return <div className={cx('query-switch', className)}>
    <span className="query-switch-key" aria-hidden="true">{label}</span>
    <SegmentedControl label={ariaLabel} value={value} options={options} onChange={onChange} />
  </div>;
}

export interface SegmentOption<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
  title?: string;
}

/** Exactly one selected view, with Base UI roving focus and arrow navigation. */
export function SegmentedControl<T extends string>({ label, value, options, onChange, className }: {
  label: string; value: T; options: readonly SegmentOption<T>[]; onChange: (value: T) => void; className?: string;
}) {
  return <ToggleGroup<T> className={cx('nav-tabs', 'ui-segmented', className)} aria-label={label} value={[value]}
    onValueChange={next => { if (next[0] !== undefined && next[0] !== value) onChange(next[0]); }}>
    {options.map(option => <Toggle<T> key={option.value} value={option.value} className="nav-tab"
      disabled={option.disabled} title={option.title}>{option.label}</Toggle>)}
  </ToggleGroup>;
}

export function Toolbar({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div {...props} className={cx('ui-toolbar', className)} />;
}

export function Panel({ className, as = 'section', ...props }: HTMLAttributes<HTMLElement> & { as?: 'div' | 'section' }) {
  const Element = as;
  return <Element {...props} className={cx('surface-card', className)} />;
}
