# -*- coding: utf-8 -*-
import os
p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "井漏判读方法讲解_算例_宜203H1-2.html")
print(os.path.exists(p), os.path.getsize(p))
os.startfile(p)
print("opened")
