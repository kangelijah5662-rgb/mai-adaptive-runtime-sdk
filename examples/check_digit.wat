;; Compute the GS1 check digit for a nonnegative numeric payload.
;; Leading zeros do not affect this right-to-left sum.
(module
  (func (export "run") (param $n i64) (result i64)
    (local $sum i64) (local $weight i64)
    (local.set $weight (i64.const 3))
    (loop $digits
      (local.set $sum (i64.add (local.get $sum)
        (i64.mul (local.get $weight) (i64.rem_u (local.get $n) (i64.const 10)))))
      (local.set $weight (i64.sub (i64.const 4) (local.get $weight)))
      (local.set $n (i64.div_u (local.get $n) (i64.const 10)))
      (br_if $digits (i64.ne (local.get $n) (i64.const 0))))
    (i64.rem_u (i64.sub (i64.const 10)
      (i64.rem_u (local.get $sum) (i64.const 10))) (i64.const 10))))
