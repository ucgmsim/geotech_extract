"""Estimates of Vs30 from CPT soundings and borehole SPT tests.

This is the optional step run by ``gex vs30``. It estimates the time-averaged
shear wave velocity of the top 30 m from the soundings and the boreholes of a
curated database, with published correlations. Start at ``run.run``; the
page docs/methods/vs30.md says why each rule of an estimate is as it is.

The equations were taken over from ``vs_calc``, a module of the Vs30 project of
ucgmsim (https://github.com/ucgmsim/Vs30; MIT licence, Copyright (c) 2020
ucgmsim). Each of the nine correlations and the three ways of making Vs30 was
checked against its paper, or, for McGann et al. (2015), against its
authors' own report. The unit weight of a CPT reading (Robertson and Cabal
2010), from which the stresses are made, was checked against secondary sources
only, as was the stepped normalisation of Robertson and Wride (1998) that
Andrus et al. (2007) take: neither paper was seen. The licence notice of
``vs_calc`` is the file ``VS_CALC_LICENSE`` in this directory, and is shipped
with the package.
"""
