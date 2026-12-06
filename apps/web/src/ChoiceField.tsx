import { ChevronDown, type LucideIcon } from "lucide-react";

export function ChoiceField({ label, icon: Icon, value, options, onChange }: {
  label: string;
  icon: LucideIcon;
  value: string;
  options: [string, string][];
  onChange: (value: string) => void;
}) {
  const text = options.find(([id]) => id === value)?.[1] ?? value;
  return <label className="choice-field">
    <span>{label}</span>
    <span className="choice-control">
      <Icon size={17} aria-hidden/>
      <span aria-hidden>{text}</span>
      <ChevronDown size={16} aria-hidden/>
      <select aria-label={label} value={value} onChange={event => onChange(event.target.value)}>
        {options.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
      </select>
    </span>
  </label>;
}
