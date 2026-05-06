import { useState } from "react";
import { TopNavigation } from "@cloudscape-design/components";
import { Mode, applyMode } from "@cloudscape-design/global-styles";
import { APP_TITLE } from "@/constants";
import "./Header.css";

const Header = () => {
  const [mode, setMode] = useState(Mode.Dark);
  applyMode(mode);

  const handleDropdownClick = ({ detail }) => {
    if (detail.id === "dark") setMode(Mode.Dark);
    if (detail.id === "light") setMode(Mode.Light);
  };

  return (
    <TopNavigation
      identity={{
        href: "/",
        title: APP_TITLE,
        logo: { src: "/aws.svg" },
      }}
      utilities={[
        {
          type: "menu-dropdown",
          text: "Settings",
          iconName: "settings",
          onItemClick: handleDropdownClick,
          items: [
            { id: "dark", text: "Dark Mode", disabled: mode === Mode.Dark },
            { id: "light", text: "Light Mode", disabled: mode === Mode.Light },
          ],
        },
      ]}
    />
  );
};

export default Header;
