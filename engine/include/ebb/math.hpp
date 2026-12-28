// Logarithm and exponential that give the same bits on every machine.
//
// C++ leaves the last digit of std::log and std::exp to each platform's maths library, so a browser
// and a server can disagree. These use only operations that IEEE 754 fixes exactly.
#pragma once

namespace ebb {

// Natural logarithm. `x` must be positive and finite.
double ln(double x);

// e to the power `x`.
double exp(double x);

// `base` to the power `exponent`, for a base of zero or more.
double pow(double base, double exponent);

}  // namespace ebb
