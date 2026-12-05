"""Safe aggregate diagnostics; never include raw rows or exception text."""
import math
class NumericMismatch(ValueError):
 def __init__(self,reported,recomputed):
  self.details={'code':'rmse_mismatch','reported':reported,'recomputed':recomputed,'absolute_difference':abs(reported-recomputed),'relative_tolerance':1e-7,'absolute_tolerance':1e-8}
  super().__init__('RMSE disagrees with independently recomputed predictions')
class ArtifactRefused(ValueError):pass
class SubprocessFailed(ValueError):pass

def check_rmse(reported,residuals):
 residuals=list(residuals)
 if not residuals:raise ValueError('no residuals')
 computed=math.sqrt(math.fsum(v*v for v in residuals)/len(residuals))
 if not math.isfinite(computed) or not math.isclose(computed,reported,rel_tol=1e-7,abs_tol=1e-8):raise NumericMismatch(reported,computed)
 return computed

def failure(error,phase):
 import subprocess
 if isinstance(error,subprocess.TimeoutExpired):category='timeout'
 elif isinstance(error,SubprocessFailed):category='subprocess_failed'
 elif isinstance(error,ArtifactRefused) or getattr(error,'artifact_refused',False):category='artifact_refused'
 elif isinstance(error,OSError) and phase=='execute':category='runtime_unavailable'
 elif phase in {'validate','seal'}:category='contract_violated'
 else:category='setup_failed'
 details=getattr(error,'details',None)
 return {'failure_category':category,'failure_phase':phase,**({'numeric_discrepancy':details} if details and all(isinstance(v,(str,int,float)) and (not isinstance(v,float) or math.isfinite(v)) for v in details.values()) else {})}
