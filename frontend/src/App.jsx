import MyTrips from "./components/MyTrips";
import { useRef, useState } from "react";
import Sidebar from "./components/Sidebar.jsx";
import ChatPanel from "./components/ChatPanel.jsx";
import ResultsPanel from "./components/ResultsPanel.jsx";
import { accountRequest, sendChatMessage, signIn, signOut, signUp } from "./services/chatService.js";
import "./styles.css";

const welcomeMessage = { id: "welcome", role: "assistant", content: "Great! I can help plan your trip. Fill in the details below to get started." };

export default function App() {
  const [token, setToken] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [creatingAccount, setCreatingAccount] = useState(false);
  const [signingIn, setSigningIn] = useState(false);
  const [signingOut, setSigningOut] = useState(false);

  async function handleAuth(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setError("");
    setNotice("");
    setSigningIn(true);
    try {
      const username = fields.get("username");
      const password = fields.get("password");
      if (creatingAccount) {
        if (password !== fields.get("confirmPassword")) throw new Error("Passwords do not match.");
        await signUp(username, password);
        setCreatingAccount(false);
        setNotice("Account created. Sign in to continue.");
      } else {
        const result = await signIn(username, password);
        setToken(result.access_token);
      }
    } catch (error) {
      setError(error instanceof TypeError ? "Could not connect to the travel service." : error.message);
    } finally {
      setSigningIn(false);
    }
  }

  async function handleSignOut() {
    setToken(null);
    setSigningOut(true);
    try {
      const response = await signOut(token);
      if (!response.ok) throw new Error("Sign-out failed");
    } catch {
      setError("Signed out on this device. The server could not revoke the session token.");
    } finally {
      setSigningOut(false);
    }
  }

  if (token) {
    return <Planner token={token} onSignOut={handleSignOut} onExpired={() => {
      setError("Your sign-in expired. Sign in again to continue.");
      setToken(null);
    }} />;
  }

  return (
    <main className="sign-in-page">
      <form key={creatingAccount ? "signup" : "login"} className="sign-in-card" onSubmit={handleAuth}>
        <h1>{creatingAccount ? "Create an account" : "Sign in"}</h1>
        <label>Username<input name="username" autoComplete="username" minLength={creatingAccount ? 3 : 1} maxLength={128} pattern={creatingAccount ? "[A-Za-z0-9_.\\-]+" : undefined} title={creatingAccount ? "Use letters, numbers, dots, underscores, or hyphens." : undefined} required /></label>
        <label>Password<input name="password" type="password" autoComplete={creatingAccount ? "new-password" : "current-password"} minLength={creatingAccount ? 12 : 1} maxLength={256} required /></label>
        {creatingAccount && <label>Confirm password<input name="confirmPassword" type="password" autoComplete="new-password" minLength={12} maxLength={256} required /></label>}
        {notice && <div role="status">{notice}</div>}
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={signingIn || signingOut}>
          {creatingAccount ? "Sign up" : "Sign in"}
        </button>
        <button type="button" className="auth-switch" disabled={signingIn || signingOut} onClick={() => {
          setCreatingAccount(!creatingAccount);
          setError("");
          setNotice("");
        }}>
          {creatingAccount ? "Back to sign in" : "Create an account"}
        </button>
      </form>
    </main>
  );
}

function SaveItinerary({ token, plan, onExpired }) {
  const [state, setState] = useState("ready");
  async function save() {
    setState("saving");
    try {
      await accountRequest(token, "plans", "POST", plan);
      setState("saved");
    } catch (error) {
      if (error.status === 401) onExpired();
      else setState("error");
    }
  }
  return <div className="planner-save">
    <button type="button" disabled={state === "saving" || state === "saved"} onClick={save}>
      {state === "saved" ? "Saved to My Trips" : state === "saving" ? "Saving…" : "Save itinerary"}
    </button>
    {state === "error" && <span role="alert">Couldn’t save this plan. Please try again.</span>}
  </div>;
}

function Planner({ token, onSignOut, onExpired }) {
  const [activePage, setActivePage] = useState("chat");
  const [activeTab, setActiveTab] = useState("flights");
  const [data, setData] = useState({});
  const [messages, setMessages] = useState([welcomeMessage]);
  const [loading, setLoading] = useState(false);
  const [trip, setTrip] = useState(null);

  const [saveVersion, setSaveVersion] = useState(0);
  const [planSummary, setPlanSummary] = useState("");
  const sessionId = useRef(null);
  const pending = useRef(false);

  function fmtDate(iso) {
    return new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  }

  function handlePlanTrip(details) {
    const dates = details.tripType === "round" ? `${fmtDate(details.departure)} – ${fmtDate(details.returnDate)}` : fmtDate(details.departure);
    const budget = details.budget ? `, budget ₹${details.budget.toLocaleString("en-IN")}` : "";
    const summary = `${details.tripType === "round" ? "Round trip" : "One-way"}: ${details.from} → ${details.to}, ${dates}, ${details.travellers} traveller${details.travellers > 1 ? "s" : ""}${budget}`;
    setActiveTab("flights");
    handleSend(summary, details);
  }

  function handleReset() {
    if (pending.current) return;
    sessionId.current = null;
    setTrip(null);
    setPlanSummary("");
    setData({});
    setActiveTab("flights");
    setMessages([welcomeMessage]);
  }

  async function handleSend(message, tripDetails = null) {
    if (pending.current) return;
    pending.current = true;
    setMessages((old) => [...old, { id: `${Date.now()}-user`, role: "user", content: message }]);
    setLoading(true);
    try {
      const response = await sendChatMessage(
        token,
        tripDetails ? "Plan this trip. Search for flights, accommodation when applicable, restaurants, and places to visit. Include a day-by-day itinerary and attractions with a brief explanation of why each sight is known." : message,
        tripDetails ? null : sessionId.current,
        tripDetails
      );
      sessionId.current = response.session_id;
      const results = response.results;
      const content = response.answer;
      setMessages((old) => [...old, { id: `${Date.now()}-assistant`, role: "assistant", content }]);
      if (response.outcome === "error") {
        if (tripDetails) { setData({}); setTrip(null); setPlanSummary(""); }
        else if (Object.keys(results).length) setData(old => ({ ...old, ...results }));
        return;
      }
      const fetched = { ...results };
      if (response.itinerary?.length) fetched.itinerary = response.itinerary;
      if (response.budget) fetched.budget = response.budget;
      const destination = tripDetails?.to || fetched.flights?.destination || fetched.hotels?.destination ||
        fetched.restaurants?.destination || fetched.attractions?.destination || fetched.attractions?.place_snapshot?.city;
      const replace = Boolean(tripDetails || (destination && destination !== data.destination));
      if (replace || Object.keys(fetched).length) {
        setData({ ...(replace ? {} : data), ...fetched, destination: destination || data.destination });
        if (replace) setTrip(tripDetails);
        setPlanSummary(response.answer);
        setSaveVersion(value => value + 1);
      }
    } catch (error) {
      if (error.status === 401) {
        onExpired();
        return;
      }
      const content = error instanceof TypeError ? "I couldn't connect to the travel service. Please try again." : error.message;
      setMessages((old) => [...old, { id: `${Date.now()}-error`, role: "assistant", content }]);
    } finally {
      setLoading(false);
      pending.current = false;
    }
  }

  return (
    <div className="app-shell">
      <Sidebar activePage={activePage} onNavigate={setActivePage} />
      <main className="main-content">
      <div className="account-actions"><button type="button" onClick={onSignOut}>Sign out</button></div>
      <div className="mobile-brand"><img src="/image.png" alt="Travelling Trev" /></div>
        {activePage === "chat" ? (
          <div className="dashboard">
            <ChatPanel messages={messages} loading={loading} trip={trip} onSend={handleSend} onPlanTrip={handlePlanTrip} onReset={handleReset} />
            <ResultsPanel saveAction={!loading && data.destination && ["flights", "hotels", "restaurants", "attractions"].some(key => data[key]) &&
              <SaveItinerary key={saveVersion} token={token} onExpired={onExpired}
                plan={{ destination: data.destination, itinerary: { trip, results: data, summary: planSummary } }} />}
              data={data} loading={loading} activeTab={activeTab} setActiveTab={setActiveTab} onAsk={handleSend} />
          </div>
        ) : (
          <MyTrips token={token} onExpired={onExpired} />
        )}
      </main>
    </div>
  );
}
