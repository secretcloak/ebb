------------------------------ MODULE Sleeping ------------------------------
(* When may an AI server be put to sleep, although several copies of the    *)
(* gateway send it requests? The rules of copies.py and servers.py.         *)
(*                                                                          *)
(* Looks at one server. Steering.tla shows why only one copy steers.        *)
EXTENDS Naturals, TLC

CONSTANTS
    Copies,
    Nobody,
    MaxVersion,     \* Look at this many changes of mind,
    MaxTerm,        \* and at this many copies that steer, one after the other.
    Acknowledge,    \* Wait until every other copy has confirmed that it stays away.
    Informed        \* A new copy takes no requests before it knows what each server is for.

VARIABLES
    asleep,         \* The server itself.
    up,
    leader, term,
    known,          \* The copies that the one that steers has heard of from Kubernetes.
    version, away,  \* What each copy was told last, and whether this server is to be left alone.
    informed,
    believes,       \* Whether each copy believes that the server is asleep.
    busy,           \* Whether each copy has requests on the server.
    order, answer,  \* On their way between the one that steers and each other copy.
    report          \* The last answer that the one that steers has got.

vars == <<asleep, up, leader, term, known, version, away, informed, believes, busy, order,
          answer, report>>

None == [term |-> 0, version |-> 0, away |-> FALSE, asleep |-> FALSE, busy |-> FALSE]
Others(c) == Copies \ {c}

Init ==
    /\ asleep = FALSE
    /\ up = [c \in Copies |-> TRUE]
    /\ leader = Nobody /\ term = 0
    /\ known = {}
    /\ version = [c \in Copies |-> 0]
    /\ away = [c \in Copies |-> FALSE]
    /\ informed = [c \in Copies |-> FALSE]
    /\ believes = [c \in Copies |-> FALSE]
    /\ busy = [c \in Copies |-> FALSE]
    /\ order = [c \in Copies |-> None]
    /\ answer = [c \in Copies |-> None]
    /\ report = [c \in Copies |-> None]

(* A copy may take over when none steers. It looks at the server first. It has waited for a   *)
(* while, so it knows of every copy that the one before it knew.                             *)
TakeOver(c) ==
    /\ up[c] /\ leader = Nobody /\ term < MaxTerm
    /\ leader' = c /\ term' = term + 1
    /\ known' = {d \in Others(c) : up[d] /\ informed[d]}
    /\ informed' = [informed EXCEPT ![c] = TRUE]
    /\ believes' = [believes EXCEPT ![c] = asleep]
    /\ report' = [d \in Copies |-> None]
    /\ UNCHANGED <<asleep, up, version, away, busy, order, answer>>

HearsOf(d) ==
    /\ leader # Nobody /\ d # leader /\ up[d] /\ d \notin known
    /\ known' = known \cup {d}
    /\ UNCHANGED <<asleep, up, leader, term, version, away, informed, believes, busy,
                   order, answer, report>>

(* It stops, for whatever reason, and may go on answering requests. *)
Yield ==
    /\ leader # Nobody
    /\ leader' = Nobody
    /\ UNCHANGED <<asleep, up, term, known, version, away, informed, believes, busy,
                   order, answer, report>>

Crash(c) ==
    /\ up[c]
    /\ up' = [up EXCEPT ![c] = FALSE]
    /\ leader' = IF leader = c THEN Nobody ELSE leader
    /\ version' = [version EXCEPT ![c] = 0]
    /\ away' = [away EXCEPT ![c] = FALSE]
    /\ informed' = [informed EXCEPT ![c] = FALSE]
    /\ believes' = [believes EXCEPT ![c] = FALSE]
    /\ busy' = [busy EXCEPT ![c] = FALSE]
    /\ UNCHANGED <<asleep, term, known, order, answer, report>>

(* The one that steers finds no report of a copy that is new. *)
Start(c) ==
    /\ ~up[c]
    /\ up' = [up EXCEPT ![c] = TRUE]
    /\ believes' = [believes EXCEPT ![c] = asleep]
    /\ order' = [order EXCEPT ![c] = None]
    /\ answer' = [answer EXCEPT ![c] = None]
    /\ report' = [report EXCEPT ![c] = None]
    /\ known' = known \ {c}
    /\ UNCHANGED <<asleep, leader, term, version, away, informed, busy>>

ChangeMind ==
    /\ leader # Nobody /\ version[leader] < MaxVersion
    /\ version' = [version EXCEPT ![leader] = @ + 1]
    /\ away' = [away EXCEPT ![leader] = ~@]
    /\ UNCHANGED <<asleep, up, leader, term, known, informed, believes, busy,
                   order, answer, report>>

SendOrder(d) ==
    /\ leader # Nobody /\ d \in known
    /\ order' = [order EXCEPT ![d] = [term |-> term, version |-> version[leader],
         away |-> away[leader], asleep |-> believes[leader], busy |-> FALSE]]
    /\ UNCHANGED <<asleep, up, leader, term, known, version, away, informed, believes, busy,
                   answer, report>>

Receive(d) ==
    /\ up[d] /\ d # leader /\ order[d].term = term    \* Older ones are refused.
    /\ version' = [version EXCEPT ![d] = order[d].version]
    /\ away' = [away EXCEPT ![d] = order[d].away]
    /\ informed' = [informed EXCEPT ![d] = TRUE]
    /\ believes' = [believes EXCEPT ![d] = order[d].asleep]
    /\ answer' = [answer EXCEPT ![d] =
         [None EXCEPT !.term = term, !.version = order[d].version, !.busy = busy[d]]]
    /\ order' = [order EXCEPT ![d] = None]
    /\ UNCHANGED <<asleep, up, leader, term, known, busy, report>>

Answered(d) ==
    /\ leader # Nobody /\ answer[d].term = term
    /\ report' = [report EXCEPT ![d] = answer[d]]
    /\ answer' = [answer EXCEPT ![d] = None]
    /\ UNCHANGED <<asleep, up, leader, term, known, version, away, informed, believes, busy, order>>

Lost(d) ==
    /\ order[d] # None \/ answer[d] # None
    /\ order' = [order EXCEPT ![d] = None]
    /\ answer' = [answer EXCEPT ![d] = None]
    /\ UNCHANGED <<asleep, up, leader, term, known, version, away, informed, believes, busy,
                   report>>

(* The one that steers may use the server until the last moment. It sees its own requests. *)
StartRequest(c) ==
    /\ up[c] /\ ~believes[c] /\ (~away[c] \/ c = leader)
    /\ Informed => informed[c]
    /\ busy' = [busy EXCEPT ![c] = TRUE]
    /\ UNCHANGED <<asleep, up, leader, term, known, version, away, informed, believes, order,
                   answer, report>>

EndRequest(c) ==
    /\ busy[c]
    /\ busy' = [busy EXCEPT ![c] = FALSE]
    /\ UNCHANGED <<asleep, up, leader, term, known, version, away, informed, believes, order,
                   answer, report>>

(* A copy that has said nothing yet, or not for a long time, counts only once it is dead. *)
AllClear ==
    \A d \in known :
        \/ ~up[d]
        \/ report[d].term = term /\ report[d].version = version[leader] /\ ~report[d].busy

FallAsleep ==
    /\ leader # Nobody /\ away[leader] /\ ~asleep /\ ~busy[leader]
    /\ Acknowledge => AllClear
    /\ asleep' = TRUE
    /\ believes' = [believes EXCEPT ![leader] = TRUE]
    /\ UNCHANGED <<up, leader, term, known, version, away, informed, busy, order, answer, report>>

WakeUp ==
    /\ leader # Nobody /\ ~away[leader] /\ asleep
    /\ asleep' = FALSE
    /\ believes' = [believes EXCEPT ![leader] = FALSE]
    /\ UNCHANGED <<up, leader, term, known, version, away, informed, busy, order, answer, report>>

Next ==
    \/ Yield \/ ChangeMind \/ FallAsleep \/ WakeUp
    \/ \E c \in Copies :
        \/ TakeOver(c) \/ HearsOf(c) \/ Crash(c) \/ Start(c) \/ SendOrder(c)
        \/ Receive(c) \/ Answered(c)
        \/ Lost(c) \/ StartRequest(c) \/ EndRequest(c)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
NobodyIsCutOff == asleep => \A c \in Copies : ~busy[c]

Symmetry == Permutations(Copies)
=============================================================================
