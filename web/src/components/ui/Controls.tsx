import { forwardRef, type ButtonHTMLAttributes, type HTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes } from 'react';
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

export function Field({ label, children, className }: { label: ReactNode; children: ReactNode; className?: string }) {
  return <label className={cx('query-field', className)}><span>{label}</span>{children}</label>;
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
