// Shared UI icons backed by lucide-react with uniform stroke weight and a11y defaults.
import {
  Activity,
  Bell,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronUp,
  CirclePlay,
  Clapperboard,
  Columns3,
  Copy,
  Download,
  Ellipsis,
  Film,
  Gamepad2,
  HardDrive,
  House,
  Info,
  LayoutGrid,
  Library,
  List,
  Lock,
  LockOpen,
  Menu,
  Moon,
  PanelLeft,
  Pause,
  Play,
  RefreshCw,
  Search,
  Shield,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Table2,
  Trash2,
  TriangleAlert,
  Tv,
  UserRound,
  X,
  type LucideIcon,
} from 'lucide-react';

type IconProps = { className?: string };

const wrap = (Icon: LucideIcon) =>
  function WrappedIcon({ className }: IconProps) {
    return (
      <Icon
        size={16}
        strokeWidth={1.6}
        aria-hidden="true"
        focusable="false"
        className={className}
      />
    );
  };

export const MenuIcon = wrap(Menu);
export const CloseIcon = wrap(X);
export const SunIcon = wrap(Sun);
export const MoonIcon = wrap(Moon);
export const SearchIcon = wrap(Search);
export const FiltersIcon = wrap(SlidersHorizontal);
export const DensityIcon = wrap(List);
export const MoreIcon = wrap(Ellipsis);
export const SidebarIcon = wrap(PanelLeft);
export const BellIcon = wrap(Bell);
export const PlayCircleIcon = wrap(CirclePlay);
export const DownloadIcon = wrap(Download);
export const PulseIcon = wrap(Activity);
export const ShieldIcon = wrap(Shield);
export const ChevronDownIcon = wrap(ChevronDown);
export const ChevronUpIcon = wrap(ChevronUp);
export const ColumnsIcon = wrap(Columns3);
export const TableIcon = wrap(Table2);
export const SparklesIcon = wrap(Sparkles);
export const InfoIcon = wrap(Info);
export const CopyIcon = wrap(Copy);
export const CheckIcon = wrap(Check);
export const PlayIcon = wrap(Play);
export const PauseIcon = wrap(Pause);
export const RefreshIcon = wrap(RefreshCw);
export const TrashIcon = wrap(Trash2);
export const HardDriveIcon = wrap(HardDrive);
export const AlertIcon = wrap(TriangleAlert);
export const BrandIcon = wrap(Clapperboard);
export const HomeIcon = wrap(House);
export const LibraryIcon = wrap(Library);
export const LockIcon = wrap(Lock);
export const UnlockIcon = wrap(LockOpen);
export const UserIcon = wrap(UserRound);
export const GridIcon = wrap(LayoutGrid);
export const FilmIcon = wrap(Film);
export const TvIcon = wrap(Tv);
export const GamepadIcon = wrap(Gamepad2);
export const BackIcon = wrap(ChevronLeft);
