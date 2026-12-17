import { useEffect, useState } from "react";
import Admin from "./Admin";
import Storefront from "./Storefront";

export default function App() {
  const [path, setPath] = useState(window.location.pathname);

  useEffect(() => {
    const onPopState = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const navigate = (nextPath: string) => {
    if (nextPath !== path) {
      window.history.pushState({}, "", nextPath);
      setPath(nextPath);
    }
  };

  const isAdmin = path.startsWith("/admin");

  return (
    <div className="app-shell">
      <header className="top-bar">
        <a
          href="/"
          className="brand"
          onClick={(e) => {
            e.preventDefault();
            navigate("/");
          }}
        >
          Corner Roast
        </a>
        <nav className="top-nav">
          <a
            href="/"
            className={!isAdmin ? "nav-link active" : "nav-link"}
            onClick={(e) => {
              e.preventDefault();
              navigate("/");
            }}
          >
            Storefront
          </a>
          <a
            href="/admin"
            className={isAdmin ? "nav-link active" : "nav-link"}
            onClick={(e) => {
              e.preventDefault();
              navigate("/admin");
            }}
          >
            Admin
          </a>
        </nav>
      </header>
      <main className="main-content">{isAdmin ? <Admin /> : <Storefront />}</main>
    </div>
  );
}
