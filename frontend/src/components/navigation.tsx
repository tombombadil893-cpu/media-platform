import { useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { Collapsible } from "radix-ui";
import {
  ChevronDown,
  CircleHelp,
  Home,
  Library,
  MonitorPlay,
  Play,
  Settings,
  SlidersHorizontal,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { useHousehold } from "@/lib/context";
import {
  adminSettings,
  personalSettings,
  watchNavigation,
  libraryNavigation,
  isNavigationActive,
  type NavigationItem,
} from "@/lib/navigation";

function NavigationLink({
  item,
  close,
}: {
  item: NavigationItem;
  close?: () => void;
}) {
  const Icon = item.icon;
  return (
    <NavLink
      to={item.path}
      end={item.end}
      onClick={close}
      className={({ isActive }) => "nav-link" + (isActive ? " active" : "")}
    >
      <Icon className="nav-icon" aria-hidden="true" />
      <span>{item.label}</span>
    </NavLink>
  );
}

function NavigationGroup({
  label,
  icon: Icon,
  items,
  children,
}: {
  label: string;
  icon: LucideIcon;
  items: NavigationItem[];
  children: ReactNode;
}) {
  const { pathname } = useLocation();
  const active = items.some((item) => isNavigationActive(pathname, item));
  const [state, setState] = useState({ pathname, open: active });
  // Reopen on navigation into a child; still allow manual collapse on the current page.
  if (state.pathname !== pathname) {
    setState({ pathname, open: active || state.open });
  }
  return (
    <Collapsible.Root
      className="nav-group"
      open={state.open}
      onOpenChange={(open) => setState({ pathname, open })}
    >
      <Collapsible.Trigger asChild>
        <Button
          type="button"
          variant="ghost"
          className={
            "nav-link nav-group-trigger" + (active ? " has-active-child" : "")
          }
        >
          <Icon className="nav-icon" aria-hidden="true" />
          <span>{label}</span>
          <ChevronDown className="nav-chevron" aria-hidden="true" />
        </Button>
      </Collapsible.Trigger>
      <Collapsible.Content className="nav-children">
        {children}
      </Collapsible.Content>
    </Collapsible.Root>
  );
}

export function Navigation({ close }: { close?: () => void }) {
  const { session } = useHousehold();
  const admin = session.user.role === "admin";
  const overview = {
    path: "/settings",
    label: "Overview",
    icon: SlidersHorizontal,
    end: true,
  };
  const settingsItems = [
    overview,
    ...personalSettings,
    ...(admin ? adminSettings : []),
  ];
  const links = (items: NavigationItem[]) =>
    items.map((item) => (
      <NavigationLink key={item.path} item={item} close={close} />
    ));
  return (
    <>
      <Link className="brand" to="/" onClick={close}>
        <span className="brand-mark">
          <MonitorPlay size={20} aria-hidden="true" />
        </span>
        Mediahouse
      </Link>
      <div className="nav-label">Your collection</div>
      <nav aria-label="Main navigation" className="main-navigation">
        <NavigationLink
          item={{ path: "/", label: "Home", icon: Home, end: true }}
          close={close}
        />
        <NavigationGroup label="Watch" icon={Play} items={watchNavigation}>
          {links(watchNavigation)}
        </NavigationGroup>
        <NavigationGroup
          label="Library"
          icon={Library}
          items={libraryNavigation}
        >
          {links(libraryNavigation)}
        </NavigationGroup>
        <NavigationLink
          item={{ path: "/assistant", label: "Assistant", icon: Sparkles }}
          close={close}
        />
        <NavigationGroup label="Settings" icon={Settings} items={settingsItems}>
          {links([overview, ...personalSettings])}
          {admin && (
            <>
              <div className="nav-section-label">Server administration</div>
              {links(adminSettings)}
            </>
          )}
        </NavigationGroup>
      </nav>
      <div className="sidebar-bottom">
        <NavigationLink
          item={{ path: "/help", label: "Help & playback", icon: CircleHelp }}
          close={close}
        />
        <div className="server-mini">
          Private household server
          <br />
          <span>{admin ? "Administrator" : "Household member"}</span>
        </div>
      </div>
    </>
  );
}
