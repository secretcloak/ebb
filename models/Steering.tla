------------------------------ MODULE Steering ------------------------------
(* Which copy of the gateway may steer? The rules of claim.py and copies.py. *)
(*                                                                         *)
(* Any copy may be slow, freeze, crash and start again at any moment. Any  *)
(* message may be late or lost. Kubernetes may be out of reach for some    *)
(* copies or for all, for as long as it likes: then its steps just do not  *)
(* happen. Time passes in steps, at the same speed for everyone.           *)
EXTENDS Naturals, TLC

CONSTANTS
    Copies,
    Nobody,
    Wait,       \* A copy takes over when the record has not changed for so long.
    Trust,      \* The one that steers trusts its right for so long. It should be shorter.
    MaxTerm,    \* Look at this many takeovers.
    AskFirst,   \* Ask the others whether they know of one that steers.
    Patient,    \* If one of them does not answer, wait as long as for the record.
    Wary,       \* A copy that was frozen while it steered steps down.
    Punctual,   \* An answer from Kubernetes that comes too late is ignored.
    CutOff      \* Copies that work may be unable to reach each other.

VARIABLES
    record,     \* In Kubernetes: who steers, and the number of the takeover.
    newest,     \* Whether each copy knows the newest version of the record.
    up, frozen,
    knows,      \* The other copies that each one has heard of from Kubernetes.
    leading, term,
    right,      \* How much longer the one that steers trusts the record,
    trust,      \* and the promise of each other copy.
    awake,      \* How long ago it last did anything, counted down.
    quiet,      \* For how long a copy has seen the record unchanged.
    bound,      \* How much longer it has promised to keep still.
    silent,     \* For how long each other copy has not answered it.
    write,      \* What it has asked Kubernetes to write.
    order       \* The orders on their way to each other copy, and the answers.

vars == <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet, bound,
          silent, write, order>>

None == [stage |-> "none", age |-> 0, term |-> 0]
Less(n) == IF n = 0 THEN 0 ELSE n - 1
Min(a, b) == IF a < b THEN a ELSE b
Others(c) == Copies \ {c}
Left(age) == IF age < Trust THEN Trust - age ELSE 0

ByPromise(c) == /\ \A d \in knows[c] : trust[c][d] > 0
                /\ Wary => awake[c] > 0

Steers(c) == up[c] /\ leading[c] /\ (right[c] > 0 \/ ByPromise(c))

Runs(c) == up[c] /\ ~frozen[c]

Init ==
    /\ record = [holder |-> Nobody, term |-> 0]
    /\ newest = [c \in Copies |-> FALSE]
    /\ up = [c \in Copies |-> TRUE]
    /\ frozen = [c \in Copies |-> FALSE]
    /\ knows = [c \in Copies |-> {}]
    /\ leading = [c \in Copies |-> FALSE]
    /\ term = [c \in Copies |-> 0]
    /\ right = [c \in Copies |-> 0]
    /\ trust = [c \in Copies |-> [d \in Copies |-> 0]]
    /\ awake = [c \in Copies |-> 0]
    /\ quiet = [c \in Copies |-> 0]
    /\ bound = [c \in Copies |-> 0]
    /\ silent = [c \in Copies |-> [d \in Copies |-> 0]]
    /\ write = [c \in Copies |-> None]
    /\ order = [c \in Copies |-> [d \in Copies |-> None]]

-----------------------------------------------------------------------------
(* What a copy forgets when it stops steering, and when it crashes. *)

StopsLeading(c, t) ==
    /\ leading' = [leading EXCEPT ![c] = FALSE]
    /\ term' = [term EXCEPT ![c] = t]
    /\ right' = [right EXCEPT ![c] = 0]
    /\ trust' = [trust EXCEPT ![c] = [d \in Copies |-> 0]]
    /\ awake' = [awake EXCEPT ![c] = 0]
    /\ silent' = [silent EXCEPT ![c] = [d \in Copies |-> 0]]

StepsDown(c, t) ==
    /\ StopsLeading(c, t)
    /\ newest' = [newest EXCEPT ![c] = FALSE]
    /\ quiet' = [quiet EXCEPT ![c] = 0]
    /\ write' = [write EXCEPT ![c] = None]
    /\ order' = [order EXCEPT ![c] = [d \in Copies |-> None]]

Crash(c) ==
    /\ up[c]
    /\ up' = [up EXCEPT ![c] = FALSE]
    /\ frozen' = [frozen EXCEPT ![c] = FALSE]
    /\ knows' = [knows EXCEPT ![c] = {}]
    /\ StepsDown(c, 0)
    /\ bound' = [bound EXCEPT ![c] = 0]
    /\ UNCHANGED record

Start(c) ==
    /\ ~up[c]
    /\ up' = [up EXCEPT ![c] = TRUE]
    /\ UNCHANGED <<record, newest, frozen, knows, leading, term, right, trust, awake, quiet, bound,
                   silent, write, order>>

Freeze(c) ==
    /\ Runs(c)
    /\ frozen' = [frozen EXCEPT ![c] = TRUE]
    /\ UNCHANGED <<record, newest, up, knows, leading, term, right, trust, awake, quiet, bound,
                   silent, write, order>>

(* The others keep asking, so a copy that wakes up finds a question waiting. *)
Thaw(c) ==
    /\ frozen[c]
    /\ frozen' = [frozen EXCEPT ![c] = FALSE]
    /\ silent' = [d \in Copies |-> [silent[d] EXCEPT ![c] = IF CutOff THEN @ ELSE 0]]
    /\ UNCHANGED <<record, newest, up, knows, leading, term, right, trust, awake, quiet, bound,
                   write, order>>

-----------------------------------------------------------------------------
(* The record. A write is sent, arrives in Kubernetes, and is answered. It  *)
(* takes effect only if the copy knew the newest version. The answer may    *)
(* get lost, and then the copy does not know what became of the write.      *)

Look(c) ==
    /\ Runs(c) /\ ~leading[c] /\ write[c] = None
    /\ knows' = [knows EXCEPT ![c] = {d \in Others(c) : up[d]}]
    /\ newest' = [newest EXCEPT ![c] = TRUE]
    /\ quiet' = [quiet EXCEPT ![c] = IF newest[c] THEN @ ELSE 0]
    /\ UNCHANGED <<record, up, frozen, leading, term, right, trust, awake, bound, silent, write,
                   order>>

SeesOthers(c) ==
    /\ Runs(c) /\ leading[c]
    /\ knows' = [knows EXCEPT ![c] = {d \in Others(c) : up[d]}]
    /\ UNCHANGED <<record, newest, up, frozen, leading, term, right, trust, awake, quiet, bound,
                   silent, write, order>>

KnowsOfOne(d) == leading[d] \/ bound[d] > 0

MayTake(c) ==
    \/ record.holder = Nobody
    \/ /\ quiet[c] = Wait
       /\ bound[c] = 0
       /\ AskFirst => \A d \in knows[c] :
            \/ Runs(d) /\ ~KnowsOfOne(d)
            \/ (~Runs(d) \/ CutOff) /\ (Patient => silent[c][d] = Wait)

SendTake(c) ==
    /\ Runs(c) /\ ~leading[c] /\ write[c] = None /\ newest[c]
    /\ MayTake(c)
    /\ LET next == 1 + (IF record.term > term[c] THEN record.term ELSE term[c])
       IN  /\ next <= MaxTerm
           /\ write' = [write EXCEPT ![c] = [stage |-> "sent", age |-> 0, term |-> next]]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet,
                   bound, silent, order>>

SendRenewal(c) ==
    /\ Runs(c) /\ leading[c] /\ write[c] = None
    /\ right[c] > 0 \/ (Wary => awake[c] > 0)
    /\ write' = [write EXCEPT ![c] = [stage |-> "sent", age |-> 0, term |-> term[c]]]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet,
                   bound, silent, order>>

Written(c) ==
    /\ write[c].stage = "sent"
    /\ IF newest[c]
       THEN /\ record' = [holder |-> c, term |-> write[c].term]
            /\ newest' = [d \in Copies |-> FALSE]
            /\ write' = [write EXCEPT ![c].stage = "done"]
       ELSE /\ write' = [write EXCEPT ![c].stage = "refused"]
            /\ UNCHANGED <<record, newest>>
    /\ UNCHANGED <<up, frozen, knows, leading, term, right, trust, awake, quiet, bound, silent,
                   order>>

(* The answer to a write names the new version. It is still the newest one unless somebody *)
(* else has written since, and nobody can without having seen that version.               *)
WriteDone(c) ==
    /\ Runs(c) /\ write[c].stage = "done"
    /\ Punctual => write[c].age < Trust    \* Otherwise the answer counts as lost.
    /\ write' = [write EXCEPT ![c] = None]
    /\ newest' = [newest EXCEPT ![c] = record = [holder |-> c, term |-> write[c].term]]
    /\ leading' = [leading EXCEPT ![c] = TRUE]
    /\ term' = [term EXCEPT ![c] = write[c].term]
    /\ right' = [right EXCEPT ![c] = Left(write[c].age)]
    /\ awake' = [awake EXCEPT ![c] = Trust]
    /\ quiet' = [quiet EXCEPT ![c] = 0]
    /\ bound' = [bound EXCEPT ![c] = 0]
    /\ silent' = [silent EXCEPT ![c] = [d \in Copies |-> 0]]
    /\ UNCHANGED <<record, up, frozen, knows, trust, order>>

(* The copy reads the record to find out why. *)
WriteRefused(c) ==
    /\ Runs(c) /\ write[c].stage = "refused"
    /\ IF leading[c] /\ record # [holder |-> c, term |-> term[c]]
       THEN /\ StepsDown(c, IF record.term > term[c] THEN record.term ELSE term[c])
            /\ UNCHANGED <<record, up, frozen, knows, bound>>
       ELSE /\ write' = [write EXCEPT ![c] = None]
            /\ newest' = [newest EXCEPT ![c] = leading[c]]
            /\ UNCHANGED <<record, up, frozen, knows, leading, term, right, trust, awake, quiet,
                           bound, silent, order>>

WriteLost(c) ==
    /\ Runs(c) /\ write[c] # None
    /\ write' = [write EXCEPT ![c] = None]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet,
                   bound, silent, order>>

Resign(c) ==
    /\ Runs(c) /\ leading[c] /\ newest[c] /\ write[c] = None
    /\ record' = [record EXCEPT !.holder = Nobody]
    /\ StopsLeading(c, term[c])
    /\ newest' = [d \in Copies |-> FALSE]
    /\ quiet' = [quiet EXCEPT ![c] = 0]
    /\ order' = [order EXCEPT ![c] = [d \in Copies |-> None]]
    /\ UNCHANGED <<up, frozen, knows, bound, write>>

-----------------------------------------------------------------------------
(* Orders and promises. *)

(* Each turn, the one that steers notes that it is not frozen, or finds out that it was. *)
Turn(c) ==
    /\ Runs(c) /\ leading[c]
    /\ IF right[c] > 0 \/ awake[c] > 0 \/ ~Wary
       THEN /\ awake' = [awake EXCEPT ![c] = Trust]
            /\ UNCHANGED <<newest, leading, term, right, trust, quiet, silent, write, order>>
       ELSE StepsDown(c, term[c])
    /\ UNCHANGED <<record, up, frozen, knows, bound>>

SendOrder(c, d) ==
    /\ Runs(c) /\ leading[c] /\ d \in knows[c] /\ order[c][d] = None
    /\ right[c] > 0 \/ (Wary => awake[c] > 0)
    /\ order' = [order EXCEPT ![c][d] = [stage |-> "sent", age |-> 0, term |-> term[c]]]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet,
                   bound, silent, write>>

Receive(c, d) ==
    /\ Runs(d) /\ order[c][d].stage = "sent"
    /\ LET asked == order[c][d].term
           refuses == asked < term[d] \/ (leading[d] /\ asked = term[d])
           answer == [order EXCEPT ![c][d].stage = IF refuses THEN "refused" ELSE "promised",
                                   ![c][d].term = IF refuses THEN term[d] ELSE asked]
       IN  IF refuses
           THEN /\ order' = answer
                /\ UNCHANGED <<newest, leading, term, right, trust, awake, quiet, bound, silent,
                               write>>
           ELSE /\ bound' = [bound EXCEPT ![d] = Wait]
                /\ IF leading[d]
                   THEN /\ StopsLeading(d, asked)
                        /\ newest' = [newest EXCEPT ![d] = FALSE]
                        /\ quiet' = [quiet EXCEPT ![d] = 0]
                        /\ write' = [write EXCEPT ![d] = None]
                        /\ order' = [answer EXCEPT ![d] = [e \in Copies |-> None]]
                   ELSE /\ term' = [term EXCEPT ![d] = asked]
                        /\ order' = answer
                        /\ UNCHANGED <<newest, leading, right, trust, awake, quiet, silent, write>>
    /\ UNCHANGED <<record, up, frozen, knows>>

Answer(c, d) ==
    /\ Runs(c) /\ leading[c]
    /\ \/ /\ order[c][d].stage = "promised"
          /\ trust' = [trust EXCEPT ![c][d] = Left(order[c][d].age)]
          /\ order' = [order EXCEPT ![c][d] = None]
          /\ UNCHANGED <<newest, leading, term, right, awake, quiet, silent, write>>
       \/ /\ order[c][d].stage = "refused"
          /\ IF order[c][d].term > term[c]
             THEN StepsDown(c, order[c][d].term)
             ELSE /\ order' = [order EXCEPT ![c][d] = None]
                  /\ UNCHANGED <<newest, leading, term, right, trust, awake, quiet, silent, write>>
    /\ UNCHANGED <<record, up, frozen, knows, bound>>

OrderLost(c, d) ==
    /\ order[c][d] # None
    /\ order' = [order EXCEPT ![c][d] = None]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term, right, trust, awake, quiet,
                   bound, silent, write>>

-----------------------------------------------------------------------------
(* Copies that do not steer keep asking the others. Whoever runs answers     *)
(* before time goes on, unless they are cut off from each other.             *)

Hears(c, d) == Runs(c) /\ Runs(d) /\ ~leading[c] /\ d \in knows[c]

Tick ==
    /\ \E heard \in [Copies -> SUBSET Copies] :
        /\ \A c \in Copies : heard[c] \subseteq {d \in Others(c) : Hears(c, d)}
        /\ CutOff \/ \A c \in Copies : heard[c] = {d \in Others(c) : Hears(c, d)}
        /\ silent' = [c \in Copies |-> [d \in Copies |->
             IF ~Patient \/ leading[c] \/ d \notin knows[c] \/ d \in heard[c] THEN 0
             ELSE IF ~Runs(c) THEN 0    \* It did not ask, so it has to begin again.
             ELSE Min(silent[c][d] + 1, Wait)]]
    /\ right' = [c \in Copies |-> Less(right[c])]
    /\ trust' = [c \in Copies |-> [d \in Copies |-> Less(trust[c][d])]]
    /\ awake' = [c \in Copies |-> Less(awake[c])]
    /\ bound' = [c \in Copies |-> Less(bound[c])]
    /\ quiet' = [c \in Copies |->
         IF up[c] /\ ~leading[c] /\ (newest[c] \/ quiet[c] > 0) THEN Min(quiet[c] + 1, Wait)
         ELSE quiet[c]]
    /\ write' = [c \in Copies |->
         IF write[c] = None THEN None ELSE [write[c] EXCEPT !.age = Min(@ + 1, Trust)]]
    /\ order' = [c \in Copies |-> [d \in Copies |->
         IF order[c][d] = None THEN None ELSE [order[c][d] EXCEPT !.age = Min(@ + 1, Trust)]]]
    /\ UNCHANGED <<record, newest, up, frozen, knows, leading, term>>

Next ==
    \/ Tick
    \/ \E c \in Copies :
        \/ Crash(c) \/ Start(c) \/ Freeze(c) \/ Thaw(c)
        \/ Look(c) \/ SeesOthers(c) \/ SendTake(c) \/ SendRenewal(c)
        \/ Written(c) \/ WriteDone(c) \/ WriteRefused(c) \/ WriteLost(c) \/ Resign(c)
        \/ Turn(c)
        \/ \E d \in Others(c) :
            SendOrder(c, d) \/ Receive(c, d) \/ Answer(c, d) \/ OrderLost(c, d)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
OnlyOneSteers == \A c, d \in Copies : Steers(c) /\ Steers(d) => c = d

EachTakeoverHasItsNumber ==
    \A c, d \in Copies : leading[c] /\ leading[d] /\ term[c] = term[d] => c = d

Symmetry == Permutations(Copies)
=============================================================================
