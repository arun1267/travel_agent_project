import { useEffect, useState } from "react";
import ResultsPanel from "./ResultsPanel";
import { accountRequest } from "../services/chatService";

function SavedResults({ plan }) {
  const data = { ...plan.itinerary.results, destination: plan.destination };
  const [tab, setTab] = useState(() => ["flights", "hotels", "restaurants", "attractions"].find(key => data[key]) || "flights");
  return <ResultsPanel data={data} activeTab={tab} setActiveTab={setTab} />;
}

export default function MyTrips({ token, onExpired }) {
  const [plans, setPlans] = useState(null);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    let active = true;
    accountRequest(token, "plans")
      .then(savedPlans => { if (active) setPlans(savedPlans); })
      .catch(error => {
        if (!active) return;
        if (error.status === 401) onExpired();
        else setNotice(error.message);
      });
    return () => { active = false; };
  }, [token, onExpired]);

  return <section className="trip-library">
    <h1>My Trips</h1>
    <p role="status">{notice}</p>
    {plans ? <section className="library-card saved-plans">
      <h2>Saved plans</h2>
      {plans.length === 0 && <p>Your saved plans will appear here.</p>}
      {plans.map(plan => {
        const { trip, results } = plan.itinerary;
        const flights = results?.flights;
        const origin = trip?.from || flights?.outbound?.source;
        const dates = [trip?.departure || flights?.outbound?.date, trip?.returnDate || flights?.return?.date].filter(Boolean);
        return <article className="plan-card" key={plan.id}>
          <SavedResults plan={plan} />
          {origin && <p>{origin} → {plan.destination}</p>}
          {dates.length > 0 && <p>{dates.join(" – ")}</p>}
          {trip?.travellers && <p>{trip.travellers} {trip.travellers === 1 ? "traveller" : "travellers"}</p>}
          {trip?.budget > 0 && <p>Budget · ₹{Number(trip.budget).toLocaleString("en-IN")}</p>}
          {plan.itinerary.summary && <details>
            <summary>View itinerary details</summary>
            <p style={{ whiteSpace: "pre-line" }}>{plan.itinerary.summary}</p>
          </details>}
        </article>;
      })}
    </section> : !notice && <p>Loading your trips…</p>}
  </section>;
}
