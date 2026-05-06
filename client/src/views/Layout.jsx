import {
  AppLayout,
  BreadcrumbGroup,
  ContentLayout,
  Flashbar,
  SideNavigation,
} from "@cloudscape-design/components";
import { Outlet, useLocation, useNavigate } from "react-router-dom";

import Header from "@/components/Header";
import { useState } from "react";
import useAlertsStore from "@/stores/useAlertsStore";

const Layout = () => {
  const [navigationOpen, setNavigationOpen] = useState(true);
  const alertItems = useAlertsStore((state) => state.alertItems);
  const navigate = useNavigate();
  const { pathname } = useLocation();

  const followLink = (e) => {
    e.preventDefault();
    navigate(e.detail.href);
  };

  const breadCrumbs = () => {
    const hrefs = pathname
      .split("/")
      .slice(1)
      .reduce(
        (allPaths, subPath) => {
          const lastPath = allPaths[allPaths.length - 1];
          allPaths.push(
            lastPath.endsWith("/") ? lastPath + subPath : `${lastPath}/${subPath}`
          );
          return allPaths;
        },
        ["/"]
      );
    return hrefs.map((href) => ({
      text: href === "/" ? "home" : href.split("/").at(-1),
      href,
    }));
  };

  const navItems = [
    {
      type: "section",
      text: "TAMS Inference",
      items: [
        { type: "link", text: "ML Inference", href: "/ml-inference" },
        { type: "link", text: "Settings", href: "/settings" },
      ],
    },
  ];

  return (
    <>
      <Header />
      <AppLayout
        notifications={<Flashbar items={alertItems} stackItems />}
        breadcrumbs={<BreadcrumbGroup onFollow={followLink} items={breadCrumbs()} />}
        navigationOpen={navigationOpen}
        onNavigationChange={({ detail }) => setNavigationOpen(detail.open)}
        navigation={<SideNavigation onFollow={followLink} items={navItems} />}
        toolsHide
        content={
          <ContentLayout disableOverlap>
            <Outlet />
          </ContentLayout>
        }
      />
    </>
  );
};

export default Layout;
