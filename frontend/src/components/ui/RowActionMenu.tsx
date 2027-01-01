import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { MoreIcon } from './Icons';

export interface RowActionMenuItem {
  label: string;
  disabled?: boolean;
  danger?: boolean;
  onSelect: () => void;
}

interface RowActionMenuProps {
  label: string;
  items: RowActionMenuItem[];
}

export function RowActionMenu({ label, items }: RowActionMenuProps) {
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>
        <button type="button" className="bp-icon-btn" aria-label={label}>
          <MoreIcon />
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          className="ws-more-menu ws-more-menu-radix"
          align="end"
          sideOffset={6}
          collisionPadding={12}
        >
          {items.map((item) => (
            <DropdownMenu.Item
              key={item.label}
              disabled={item.disabled}
              className={`ws-menu-item${item.danger ? ' is-danger' : ''}`}
              onSelect={() => item.onSelect()}
            >
              {item.label}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
