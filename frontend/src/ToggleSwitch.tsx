import "./ToggleSwitch.css";

// An on/off switch with its label; clicking it asks for the other state (the caller saves it and sets checked).
export default function ToggleSwitch({ checked, onChange, disabled = false, label, title }: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  label: string;
  title?: string;
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} className="toggle-switch" disabled={disabled} title={title}
      onClick={() => onChange(!checked)}>
      <span aria-hidden="true" className="toggle-switch-track"><span className="toggle-switch-thumb" /></span>
      {label}
    </button>
  );
}
