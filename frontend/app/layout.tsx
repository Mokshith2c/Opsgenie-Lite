import "@fontsource-variable/ibm-plex-sans";
import "./globals.css";
import Navbar from "../components/Navbar";
import { ToastProvider } from "../components/ToastProvider";
import { LiveProvider } from "../components/LiveProvider";

export const metadata = {
  title: "OpsGenie-Lite — AI Data Center Incident Triage",
  description: "Monitor data center servers, investigate incidents with structured AI analysis, and approve safe actions.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 lg:pl-64">
        <LiveProvider>
          <ToastProvider>
            <Navbar />
            <div className="min-h-screen">{children}</div>
          </ToastProvider>
        </LiveProvider>
      </body>
    </html>
  );
}
