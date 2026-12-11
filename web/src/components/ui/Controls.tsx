import { Children, Fragment, forwardRef, isValidElement, useLayoutEffect, useRef, type ButtonHTMLAttributes, type CSSProperties, type HTMLAttributes, type InputHTMLAttributes, type ReactElement, type ReactNode } from 'react';
import { Select as BaseSelect } from '@base-ui/react/select';
import { Toggle } from '@base-ui/react/toggle';
import { ToggleGroup } from '@base-ui/react/toggle-group';
import { Check } from 'lucide-react';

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

interface SelectOption { value: string; label: ReactNode; text: string; disabled: boolean }
interface SelectGroup { label?: string; options: SelectOption[] }

const textOf = (node: ReactNode): string => {
  if (node == null || typeof node === 'boolean') return '';
  if (typeof node === 'string' || typeof node === 'number') return String(node);
  if (Array.isArray(node)) return node.map(textOf).join('');
  if (isValidElement<{ children?: ReactNode }>(node)) return textOf(node.props.children);
  return '';
};

/** Reads native-style <option> and <optgroup> children, so call sites keep their markup. */
function readOptions(children: ReactNode): SelectGroup[] {
  const groups: SelectGroup[] = [];
  let loose: SelectGroup | null = null;
  const toOption = (el: ReactElement<{ value?: string | number; children?: ReactNode; disabled?: boolean }>): SelectOption => ({
    value: String(el.props.value ?? textOf(el.props.children)), label: el.props.children,
    text: textOf(el.props.children), disabled: Boolean(el.props.disabled),
  });
  const visit = (nodes: ReactNode) => Children.forEach(nodes, (child) => {
    if (!isValidElement<{ children?: ReactNode; label?: string }>(child)) return;
    if (child.type === Fragment) { visit(child.props.children); return; }
    if (child.type === 'optgroup') {
      const group: SelectGroup = { label: child.props.label, options: [] };
      Children.forEach(child.props.children, (opt) => {
        if (isValidElement(opt) && opt.type === 'option') group.options.push(toOption(opt as ReactElement<{ value?: string }>));
      });
      groups.push(group);
      loose = null;
      return;
    }
    if (child.type === 'option') {
      if (!loose) { loose = { options: [] }; groups.push(loose); }
      loose.options.push(toOption(child as ReactElement<{ value?: string }>));
    }
  });
  visit(children);
  return groups;
}

export interface SelectProps {
  value: string | number;
  onValueChange: (value: string) => void;
  /** Native-style <option> elements, optionally inside <optgroup>. */
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
  id?: string;
  title?: string;
  disabled?: boolean;
  'aria-label'?: string;
  'aria-describedby'?: string;
}

/** A field that opens the app's own list instead of the platform's menu. The
 *  trigger keeps the field box and sizes to its longest option, as a native
 *  select does, so the box never jumps when the value changes. */
export const Select = forwardRef<HTMLButtonElement, SelectProps>(function Select(
  { value, onValueChange, children, className, disabled, ...triggerProps }, ref,
) {
  const groups = readOptions(children);
  const options = groups.flatMap((group) => group.options);
  const items = Object.fromEntries(options.map((option) => [option.value, option.label]));
  const current = String(value);
  const renderOption = (option: SelectOption) => (
    <BaseSelect.Item key={option.value} value={option.value} disabled={option.disabled}
      className="ui-select-item" data-value={option.value}>
      <BaseSelect.ItemText className="ui-select-item-text">{option.label}</BaseSelect.ItemText>
      <BaseSelect.ItemIndicator className="ui-select-check"><Check size={13} aria-hidden="true" /></BaseSelect.ItemIndicator>
    </BaseSelect.Item>
  );
  return <BaseSelect.Root value={current} items={items} disabled={disabled} modal={false}
    onValueChange={(next) => { if (next != null && String(next) !== current) onValueChange(String(next)); }}>
    <BaseSelect.Trigger {...triggerProps} ref={ref} data-value={current}
      className={cx('select-input', 'ui-select-trigger', className)}>
      <span className="ui-select-value">
        <BaseSelect.Value className="ui-select-current" />
        {options.map((option) => <span key={option.value} className="ui-select-sizer" aria-hidden="true">{option.text}</span>)}
      </span>
    </BaseSelect.Trigger>
    <BaseSelect.Portal>
      <BaseSelect.Positioner className="ui-select-positioner" alignItemWithTrigger={false}
        side="bottom" align="start" sideOffset={4} collisionPadding={8}>
        <BaseSelect.Popup className="ui-select-popup">
          <BaseSelect.List className="ui-select-list">
            {groups.map((group, index) => group.label
              ? <BaseSelect.Group key={group.label} className="ui-select-group">
                  <BaseSelect.GroupLabel className="ui-select-group-label">{group.label}</BaseSelect.GroupLabel>
                  {group.options.map(renderOption)}
                </BaseSelect.Group>
              : <Fragment key={`loose-${index}`}>{group.options.map(renderOption)}</Fragment>)}
          </BaseSelect.List>
        </BaseSelect.Popup>
      </BaseSelect.Positioner>
    </BaseSelect.Portal>
  </BaseSelect.Root>;
});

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
