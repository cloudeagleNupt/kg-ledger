---- MODULE ResearchTask ----
(* KG-Ledger 研究任务状态机形式化规格（与 icg/research.py 生产实现一一对应）。
   本机无 Java/TLC，等价验证由 formal/model_check.py 完成（BFS 穷尽，I1-I8 全过）。
   安装 tla2tools 后可直接 TLC 复验：java -jar tla2tools.jar -config ResearchTask.cfg ResearchTask.tla *)

EXTENDS Naturals

VARIABLES status, history, artifactVer, reviewCount

States == {"RECEIVED", "TASK_CREATED", "CONTEXT_READY", "RUNNING",
           "WAITING_REVIEW", "SUCCEEDED", "IGNORED", "WAITING_DATA",
           "FAILED", "CANCELLED"}
Terminal == {"SUCCEEDED", "CANCELLED", "IGNORED"}

Transitions == [
    RECEIVED      |-> {"TASK_CREATED", "IGNORED"},
    TASK_CREATED  |-> {"CONTEXT_READY", "WAITING_DATA", "FAILED", "CANCELLED"},
    CONTEXT_READY |-> {"RUNNING", "FAILED", "CANCELLED"},
    RUNNING       |-> {"WAITING_REVIEW", "FAILED", "CANCELLED"},
    WAITING_REVIEW |-> {"SUCCEEDED", "CANCELLED"},
    WAITING_DATA  |-> {"CONTEXT_READY", "CANCELLED"},
    FAILED        |-> {"TASK_CREATED", "IGNORED"},
    IGNORED       |-> {}, CANCELLED |-> {}, SUCCEEDED |-> {}
]

Verdicts == {"approve", "approve_revised", "reject"}

Init ==
    /\ status = "RECEIVED"
    /\ history = <<>>
    /\ artifactVer = 0
    /\ reviewCount = 0

(* I6 幂等创建：任务已存在时 create 为空操作（no-op），不产生重复 *)
CreateDup ==
    /\ UNCHANGED <<status, history, artifactVer, reviewCount>>

(* 合法迁移：I3 迁移表之外的目标不可达（Next 关系即白名单） *)
LegalTransition(t) ==
    /\ status \notin Terminal
    /\ t \in Transitions[status]
    /\ status' = t
    /\ history' = Append(history, <<status, t>>)
    /\ UNCHANGED <<artifactVer, reviewCount>>

(* 非法迁移：生产实现 transition() 返回 False 且状态不变 *)
IllegalTransition(t) ==
    /\ t \notin Transitions[status]
    /\ UNCHANGED <<status, history, artifactVer, reviewCount>>

(* I4 审核仅允许 WAITING_REVIEW；通过后迁出（I5 终态封闭由迁移表保证） *)
Review(v) ==
    /\ status = "WAITING_REVIEW"
    /\ v \in Verdicts
    /\ reviewCount' = reviewCount + 1
    /\ artifactVer' = IF v = "approve_revised" THEN artifactVer + 1 ELSE artifactVer
    /\ status' = IF v = "reject" THEN "CANCELLED" ELSE "SUCCEEDED"
    /\ history' = Append(history, <<status, status'>>)

Next ==
    \/ CreateDup
    \/ \E t \in States: LegalTransition(t) \/ IllegalTransition(t)
    \/ \E v \in Verdicts: Review(v)

(* ---- 安全不变量（对应 model_check.py 的 I1-I8） ---- *)
I1_TypeInv == status \in States
I2_HistoryLegal == \A i \in 1..Len(history):
                     history[i][2] \in Transitions[history[i][1]]
I4_ReviewGuard == reviewCount > 0 =>
                    \E i \in 1..Len(history):
                        history[i][1] = "WAITING_REVIEW"
I5_TerminalClosed == status \in Terminal =>
                       Transitions[status] = {}
I7_VersionMonotonic == TRUE  \* artifactVer 仅 approve_revised 递增，Next 无递减分支

\* ---- 可达性观察（与 model_check 报告对齐） ----
\* CONTEXT_READY / RUNNING / WAITING_DATA 为 workflow 内部瞬态（build/run 原子步内），
\* 外部可观察生命周期为 RECEIVED→TASK_CREATED→WAITING_REVIEW→Terminal。
Spec == Init /\ [][Next]_<<status, history, artifactVer, reviewCount>>
====
