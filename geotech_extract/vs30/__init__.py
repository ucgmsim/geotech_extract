"""Estimates of Vs30 from CPT soundings and borehole SPT tests.

This is the optional step run by ``gex vs30``. It estimates the time-averaged
shear wave velocity of the top 30 m from the soundings and the boreholes of a
curated database, with published correlations.

The equations were taken over from ``vs_calc``, a module of the Vs30 project of
ucgmsim (https://github.com/ucgmsim/Vs30; MIT licence, Copyright (c) 2020
ucgmsim), and each was checked against its paper. The licence notice of
``vs_calc`` is the file ``VS_CALC_LICENSE`` in this directory, and is shipped
with the package.
"""
