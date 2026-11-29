import {
  Activity,
  AudioLines,
  Bell,
  Bookmark,
  CalendarDays,
  Clapperboard,
  Clock,
  DatabaseBackup,
  Download,
  Film,
  HardDrive,
  History,
  Palette,
  Plug,
  RadioTower,
  ScrollText,
  Shield,
  Tags,
  Tv,
  Users,
  MonitorPlay,
  type LucideIcon,
} from "lucide-react";

export interface NavigationItem {
  path: string;
  label: string;
  icon: LucideIcon;
  description?: string;
  end?: boolean;
}

export const watchNavigation: NavigationItem[] = [
  { path: "/anime", label: "Anime", icon: Clapperboard },
  { path: "/movies", label: "Movies", icon: Film },
  { path: "/tv", label: "TV Shows", icon: Tv },
];

export const libraryNavigation: NavigationItem[] = [
  { path: "/watchlist", label: "Watchlist", icon: Bookmark },
  { path: "/downloads", label: "Downloads", icon: Download },
  { path: "/calendar", label: "Calendar", icon: CalendarDays },
  { path: "/history", label: "Listory", icon: History },
];

// Shared by the sidebar and the existing Settings overview, so new sections stay in sync.
export const personalSettings: NavigationItem[] = [
  {
    path: "/settings/profile",
    label: "Profile & appearance",
    icon: Palette,
    description: "Name, languages and the Default theme.",
  },
  {
    path: "/settings/audio",
    label: "Audio & quality",
    icon: AudioLines,
    description: "DUB choices, quality and download rules.",
  },
  {
    path: "/settings/notifications",
    label: "Notifications",
    icon: Bell,
    description: "Manage monitoring notices for your titles.",
  },
  {
    path: "/settings/account",
    label: "Account & security",
    icon: Shield,
    description: "Change your password and revoke sessions.",
  },
  {
    path: "/devices",
    label: "Devices & players",
    icon: MonitorPlay,
    description: "Inspect active browser players.",
  },
  {
    path: "/profiles",
    label: "Household profiles",
    icon: Users,
    description: "Choose or create a profile.",
  },
];

export const adminSettings: NavigationItem[] = [
  {
    path: "/admin/accounts",
    label: "Accounts",
    icon: Users,
    description: "Create and disable household accounts.",
  },
  {
    path: "/admin/providers",
    label: "Providers",
    icon: RadioTower,
    description: "Permissions, feed status and enrollment.",
  },
  {
    path: "/admin/metadata",
    label: "Metadata",
    icon: Tags,
    description: "Review identities, episodes and English synopses.",
  },
  {
    path: "/admin/storage",
    label: "Storage",
    icon: HardDrive,
    description: "Capacity, health and library scans.",
  },
  {
    path: "/admin/schedules",
    label: "Download schedule",
    icon: Clock,
    description: "Effective download windows and bandwidth.",
  },
  {
    path: "/admin/integrations",
    label: "Integrations",
    icon: Plug,
    description: "Optional Telegram and Gemini connections.",
  },
  {
    path: "/admin/backups",
    label: "Backups & recovery",
    icon: DatabaseBackup,
    description: "Private metadata backups and restore workflow.",
  },
  {
    path: "/admin/system",
    label: "System",
    icon: Activity,
    description: "Readiness, workers and jobs.",
  },
  {
    path: "/admin/audit",
    label: "Activity log",
    icon: ScrollText,
    description: "Administrative and account audit events.",
  },
];

export function isNavigationActive(pathname: string, item: NavigationItem) {
  return (
    pathname === item.path ||
    (!item.end && pathname.startsWith(item.path + "/"))
  );
}
