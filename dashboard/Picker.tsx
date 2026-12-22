import { Combobox, ComboboxContent, ComboboxEmpty, ComboboxInput, ComboboxItem,
  ComboboxItemIndicator, ComboboxLabel, ComboboxList, ComboboxTrigger } from "@ui-sdk/react/combobox";
import { Check, ChevronDown } from "lucide-react";
import { useState } from "react";
import { GlassPopupAnchor, GlassPopupSurface, useGlassPopup } from "./liquid-glass/glass-popup";
import { GlassSelect } from "./liquid-glass/glass-select";
import css from "./Picker.module.css";

interface PickerProps {
  name: string;
  label: string;
  value: string;
  options: { value: string; label: string }[];
  onSelect: (value: string) => void;
  placeholder?: string;
  searchable?: boolean;
  disabled?: boolean;
}

export default function Picker({searchable, onSelect, ...props}: PickerProps) {
  const commit = (next: string | null) => {
    if (next !== null && next !== props.value) onSelect(next);
  };
  return searchable
    ? <SearchPicker {...props} commit={commit}/>
    : <GlassSelect {...props} value={props.value || null} className={css.field} onValueChange={commit}/>;
}

// The field filters the list. Only a committed option belongs in the deployment request.
function SearchPicker({name, label, options, placeholder, disabled, value, commit}:
  Omit<PickerProps, "onSelect"> & {commit:(next:string|null)=>void}) {
  // Reveal all matches together, even when the only match is at the end of a long subscription.
  const popup = useGlassPopup({matchWidth:true, opening:"grow"});
  const [anchor,setAnchor] = useState<HTMLDivElement | null>(null);
  const display = (key:string) => options.find(o => o.value === key)?.label ?? "";
  return <Combobox<string> value={value || null} name={name} disabled={disabled} autoHighlight="always"
    itemToLabel={display} loop={false} onValueChange={commit}
    announcement={change=>change.type==="results" ? `匹配 ${change.count} 项` : null}>
    <div className={css.field}>
      <ComboboxLabel>{label}{options.length > 0 && <span>共 {options.length} 项</span>}</ComboboxLabel>
      <div ref={setAnchor} data-glass-host="" className={css.control}>
        <GlassPopupAnchor popup={popup}/>
        <ComboboxInput id={name} autoComplete="off" placeholder={placeholder} title={display(value)}
          aria-required={!!placeholder} onFocus={e=>e.currentTarget.select()} onChange={e=>e.stopPropagation()}/>
        <ComboboxTrigger aria-label={"展开"+label}><ChevronDown aria-hidden="true"/></ComboboxTrigger>
      </div>
    </div>
    <ComboboxContent anchor={anchor} data-glass-popup="" data-glass-skip="" sideOffset={12} className={css.menu}>
      <GlassPopupSurface popup={popup}/>
      <ComboboxList>
        {options.map(option=><ComboboxItem key={option.value} value={option.value} label={option.label}>
          <span>{option.label}</span><ComboboxItemIndicator><Check aria-hidden="true"/></ComboboxItemIndicator>
        </ComboboxItem>)}
      </ComboboxList>
      <ComboboxEmpty>没有匹配项，请更换关键词</ComboboxEmpty>
    </ComboboxContent>
  </Combobox>;
}
