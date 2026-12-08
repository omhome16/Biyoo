import { Workspace } from "../components/workspace";

export const dynamic = "force-dynamic";

export default function Page() {
  return <Workspace desktopPort={process.env.BIYOO_VNC_PORT ?? "6081"} />;
}
