"""Draft scientific fixture and native task contracts, no timing entry point.

Generate synthetic fixtures once in controlled setup, archive file hashes,
then load the identical bytes in each target environment. Target imports are
lazy; validation and model predictions for fit-only cases occur outside phase.
"""
from __future__ import annotations
import hashlib
import json
import random
import struct
from pathlib import Path

def dimensions(scale):
    n,m,d,s=(scale[k] for k in ("train","test","features","matrix"))
    if min(n,m,d,s)<1 or n<=d:raise ValueError("invalid dimensions")
    return n,m,d,s

def rows(scale,seed):
    """Yield named rows in deterministic order, using only bounded memory."""
    rng=random.Random(seed)
    n,m,d,s=dimensions(scale)
    beta=[(j%7-3)/4 for j in range(d)]
    for part,count in (("train",n),("test",m)):
        for _ in range(count):
            x=[(rng.getrandbits(16)-32768)/32768*(1+j%4) for j in range(d)]
            signal=sum(a*b for a,b in zip(x,beta))
            yr=signal+0.5+(rng.getrandbits(12)-2048)/2048
            yc=float(signal+(rng.getrandbits(14)-8192)/2048>0)
            yield f"x_{part}",x
            yield f"yr_{part}",[yr]
            yield f"yc_{part}",[yc]
    for k in ("a","b"):
        for _ in range(s):
            yield k,[(rng.getrandbits(8)-128)/128 for _ in range(s)]

def shapes(scale):
    n,m,d,s=dimensions(scale)
    return {"x_train":(n,d),"x_test":(m,d),"yr_train":(n,),"yr_test":(m,),
            "yc_train":(n,),"yc_test":(m,),"a":(s,s),"b":(s,s)}

def fixture_arrays(scale,seed):
    """Convenience for tiny reference tests only."""
    arrays={k:(shape,[]) for k,shape in shapes(scale).items()}
    for k,row in rows(scale,seed):arrays[k][1].extend(row)
    return arrays

def write_fixture(path,scale,seed):
    from contextlib import ExitStack
    from math import prod
    path=Path(path)
    sizes=shapes(scale)
    path.mkdir(parents=True,exist_ok=False)
    hashes={k:hashlib.sha256() for k in sizes}
    counts={k:0 for k in sizes}
    with ExitStack() as stack:
        handles={k:stack.enter_context((path/f"{k}.f64le").open("xb")) for k in sizes}
        for k,row in rows(scale,seed):
            raw=struct.pack(f"<{len(row)}d",*row)
            handles[k].write(raw);hashes[k].update(raw);counts[k]+=len(raw)
    if any(counts[k]!=prod(shape)*8 for k,shape in sizes.items()):
        raise ValueError("fixture byte count mismatch")
    entries={k:dict(shape=shape,bytes=counts[k],sha256=hashes[k].hexdigest()) for k,shape in sizes.items()}
    manifest=dict(schema=1,seed=seed,scale=scale,arrays=entries)
    (path/"manifest.json").write_text(json.dumps(manifest,indent=2)+"\n")
    return manifest

def load_fixture(path):
    import numpy as np
    path=Path(path)
    manifest=json.loads((path/"manifest.json").read_text())
    if manifest["schema"]!=1:raise ValueError("unsupported fixture schema")
    expected=shapes(manifest["scale"])
    if set(expected)!=set(manifest["arrays"]):raise ValueError("fixture array set mismatch")
    result={}
    for name,meta in manifest["arrays"].items():
        if tuple(meta["shape"])!=expected[name]:raise ValueError("fixture shape mismatch")
        raw=(path/f"{name}.f64le").read_bytes()
        if len(raw)!=meta["bytes"] or hashlib.sha256(raw).hexdigest()!=meta["sha256"]:
            raise ValueError(f"fixture hash mismatch: {name}")
        result[name]=np.frombuffer(raw,dtype="<f8").reshape(meta["shape"]).copy()
    return result

def prepare_case(case,arrays):
    """Return materializing callable and untimed check; never execute timing."""
    import numpy as np
    a,b=arrays["a"],arrays["b"]
    X,Z,yr,yc=arrays["x_train"],arrays["x_test"],arrays["yr_train"],arrays["yc_train"]
    if case["id"]=="numpy-gemm":
        # Exact binary rational result, independent spot products and row sums.
        n=a.shape[0]; rng=random.Random(991)
        loc=[(rng.randrange(n),rng.randrange(n)) for _ in range(32)]
        checks=[sum(float(a[i,k])*float(b[k,j]) for k in range(n)) for i,j in loc]
        b_sums=[sum(map(float,row)) for row in b]
        sums=[sum(float(x)*y for x,y in zip(row,b_sums)) for row in a]
        def verify(out):
            if out.shape!=a.shape or not np.isfinite(out).all():raise ValueError("invalid GEMM output")
            if any(out[i,j]!=v for (i,j),v in zip(loc,checks)) or not np.array_equal(out.sum(axis=1),sums):
                raise ValueError("GEMM reference mismatch")
            return {"checked_elements":len(loc),"checked_row_sums":n}
        return lambda:a@b,verify
    if case["id"]=="scipy-solve":
        from scipy.linalg import solve
        # Strict diagonal dominance, known solution.
        m=a.copy();n=m.shape[0];m[np.diag_indices(n)]+=2*n
        expected=np.arange(n,dtype=np.float64)/n
        rhs=m@expected
        def verify(out):
            err=float(np.max(np.abs(out-expected)))
            if not np.isfinite(out).all() or err>1e-10:raise ValueError("solve reference mismatch")
            return {"max_abs_error":err}
        return lambda:solve(m,rhs,assume_a="gen",check_finite=True),verify
    from sklearn.linear_model import LinearRegression,LogisticRegression,Ridge,Lasso
    from sklearn.neighbors import KNeighborsClassifier
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import Pipeline
    est=case["estimator"]
    logistic=lambda:LogisticRegression(solver="lbfgs",C=1.0,tol=1e-8,max_iter=1000,fit_intercept=True)
    if est=="ols":model=LinearRegression(fit_intercept=True);y=yr
    elif est=="ridge":model=Ridge(alpha=1.0,solver="cholesky",fit_intercept=True);y=yr
    elif est=="lasso":model=Lasso(alpha=.01,tol=1e-8,max_iter=10000,selection="cyclic",fit_intercept=True);y=yr
    elif est=="logistic":model=logistic();y=yc
    elif est=="standardized_logistic":model=Pipeline([("scale",StandardScaler()),("model",logistic())]);y=yc
    elif est=="knn":
        model=KNeighborsClassifier(n_neighbors=5,algorithm="brute",metric="euclidean",weights="uniform",n_jobs=1)
        model.fit(X,yc)  # predict-only contract
        # Independent reference on sampled rows, reject boundary ties.
        ids=list(range(min(16,len(Z))));expected=[]
        for j in ids:
            distances=np.sum((X-Z[j])**2,axis=1); idx=np.argsort(distances,kind="stable")
            if distances[idx[4]]==distances[idx[5]]:raise ValueError("KNN boundary tie")
            expected.append(int(sum(yc[idx[:5]])>=3))
        def verify(out):
            if out.shape!=(len(Z),) or not np.isin(out,[0,1]).all() or not np.array_equal(out[ids],expected):
                raise ValueError("KNN prediction reference mismatch")
            return {"checked_predictions":len(ids),"output_rows":len(out)}
        return lambda:model.predict(Z),verify
    else:raise ValueError(est)
    def call():
        model.fit(X,y)
        return (model,model.predict(Z)) if est=="standardized_logistic" else model
    def verify(out):
        fitted=out[0] if est=="standardized_logistic" else out
        base=fitted.named_steps["model"] if est=="standardized_logistic" else fitted
        features=fitted.named_steps["scale"].transform(X) if est=="standardized_logistic" else X
        coef=np.asarray(base.coef_).reshape(-1)
        intercept=float(np.asarray(base.intercept_).reshape(-1)[0])
        score=features@coef+intercept
        if not np.isfinite(score).all() or not np.isfinite(coef).all():raise ValueError("nonfinite fit")
        if est in ("logistic","standardized_logistic"):
            # LBFGS minimizes sum logistic loss + 1/2 ||coef||^2 at C=1.
            prob=np.exp(-np.logaddexp(0,-score))
            residual=prob-y
            gradient=features.T@residual+coef
            gap=max(float(np.max(np.abs(gradient))),abs(float(np.sum(residual))))/len(y)
            objective=float(np.mean(np.logaddexp(0,score)-y*score)+.5*(coef@coef)/len(y))
            if int(np.max(base.n_iter_))>=1000 or gap>1e-4:raise ValueError("logistic convergence check")
            if est=="standardized_logistic":
                test_score=fitted.named_steps["scale"].transform(Z)@coef+intercept
                if not np.array_equal(out[1],(test_score>0).astype(int)):raise ValueError("pipeline prediction mismatch")
        else:
            residual=score-y
            gradient=features.T@residual
            if est=="ridge":gradient=gradient+coef
            gradient=gradient/len(y)
            if est=="lasso":
                gradient=np.where(coef!=0,gradient+.01*np.sign(coef),np.maximum(np.abs(gradient)-.01,0))
                if base.n_iter_>=10000:raise ValueError("lasso iteration limit")
            gap=max(float(np.max(np.abs(gradient))),abs(float(np.mean(residual))))
            objective=float(.5*np.mean(residual**2))
            if est=="ridge":objective+=.5*float(coef@coef)/len(y)
            if est=="lasso":objective+=.01*float(np.abs(coef).sum())
            if gap>1e-4:raise ValueError("regression stationarity check")
        return {"objective":objective,"stationarity_inf_norm":gap,"iterations":getattr(base,"n_iter_",None).tolist() if hasattr(getattr(base,"n_iter_",None),"tolist") else getattr(base,"n_iter_",None)}
    return call,verify

def main():
    import argparse
    p=argparse.ArgumentParser(description="Generate frozen scientific fixtures only (no timing).")
    p.add_argument("--protocol",type=Path,required=True)
    p.add_argument("--scale",required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--generate",action="store_true",required=True)
    a=p.parse_args()
    spec=json.loads(a.protocol.read_text())
    write_fixture(a.output,spec["scales"][a.scale],spec["fixture_seed"])
    print(a.output/"manifest.json")

if __name__=="__main__":main()
