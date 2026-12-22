# 主页访客地图

主页继续从 `main` 发布。工作流计划于北京时间每天 06:23 自动运行，GitHub 排队时可能延迟。运行成功后，工作流向独立分支 `visitor-map` 写入地图 `world.svg` 和城市汇总 `cities.json`。不需要改变 GitHub Pages 的发布来源。未配置时不会调用 Google 或生成测试数据。

## 一次性接入

1. 在 [Google Analytics](https://analytics.google.com/analytics/web/) 创建专用 GA4 媒体资源，时区选中国标准时间（UTC+8），为 `https://weiran-xiong.github.io` 添加网站数据流。将 [G- 开头的衡量 ID](https://support.google.com/analytics/answer/12270356?hl=zh-Hans) 填入根目录 `_config.yml` 的 `google_analytics_id`，将 [纯数字媒体资源 ID](https://developers.google.com/analytics/devguides/reporting/data/v1/property-id?hl=zh-cn) 填入本目录 `settings.json` 的 `property_id`。保留双引号。无需另贴 gtag。启用前检查网站的隐私告知和访客同意设置。
2. 在 [Google Cloud](https://console.cloud.google.com/projectcreate) 新建一个空白项目。打开 [Cloud Shell](https://shell.cloud.google.com/)，从工具栏上传本目录的 `setup-cloud.sh`，在终端执行以下命令，把 `YOUR_PROJECT_ID` 换成该项目的英文 ID。请使用自己拥有的新项目，勿复用已有同名身份池或服务账号。

   ```sh
   tr -d '\r' < setup-cloud.sh | bash -s -- YOUR_PROJECT_ID
   ```

   脚本会在指定项目启用 Google Analytics Data API 和身份验证相关 API，创建专用服务账号和身份池，仅授权此仓库的 `main` 分支中指定的定时或手动工作流获取短期凭据。它不创建私钥，不授予项目管理权限，也不修改 GA4 的用户权限。[Google 身份联合说明](https://cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines)
3. 将脚本末尾的 `project_id`、`project_number` 填入 `settings.json`。在 GA4 的管理页面进入「媒体资源访问权限管理」，将脚本显示的服务账号邮箱添加为该媒体资源的[查看者](https://support.google.com/analytics/answer/9305587?hl=zh-Hans)，取消邮件通知。不需要发送、上传或提交密钥。
4. 用 GitHub Desktop 将主页修改提交并推送到 `main`。在 GitHub 的 Actions 页面选择 [Visitor map](https://github.com/Weiran-Xiong/weiran-xiong.github.io/actions/workflows/visitor-map.yml)，在 `main` 上运行一次 Run workflow，或等候定时任务。身份授权传播与 GA4 报表可能有延迟。有可定位城市后，地图会在 Flag Counter 下方出现。图像主地址和备用地址均不可用时自动隐藏。

## 指标与备份

- 使用 [GA4 的 screenPageViews](https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema) 按网站主机名、国家或地区代码、城市汇总。重复浏览计入 PV。主页地图展示城市数和国家或地区数，Flag Counter 保留总浏览量。原有 Flag Counter 的历史数据独立保留，不合并计数。GA4 可用性、拦截器与报表延迟可能让两者不同。
- 地图上的 Countries / regions 统计 GA4 和 [Flag Counter 国家或地区汇总](https://s01.flagcounter.com/countries/cRvL/) 中出现过的国家或地区，按两位代码去重。每次运行读取一次汇总页，页面改版或暂时不可用时沿用已有记录。若 GA4 有额外地区，或两端更新时间不同，总数可能与上方展示的旗帜数不同。
- `settings.json` 中的 `flag_counter.countries` 保存 2026 年 12 月 22 日核实的首批 8 个代码。后续代码保存在 `cities.json` 的 `flag_counter` 字段中。新增的旗帜只补充国家或地区数，不自动推测城市。
- `flag_counter.historical_city_weights` 保存同日选定的代表城市及固定绘图权重。七个当时缺少城市记录的地区按 Flag Counter 访客数分配（JP 9、US 5、DE 4、HK 2、JO 1、GB 1、SG 1）。中国的广州、上海沿用 GA4 数据，另选北京、成都、武汉、长春、深圳、南充各给 1 份示意权重，未将 CN 的 14 位访客再次计入。代表城市仅作示意，无法据此推断访客所在的城市或学校。
- Mapped cities 统计图中不同的城市，包括代表城市。绘图时按国家或地区代码与城市名合并，圆点权重为 GA4 累计浏览量加上一次固定的历史权重。两种计数口径不同，圆点大小仅表示相对权重。反复运行不会重复累加。`cities.json` 的 `totals` 和 `archived` 仅保留 GA4 汇总。
- 悬停、点按或键盘聚焦圆点时，标签显示英文城市名和国家名。香港、澳门和台湾城市的国家名使用 `China`，例如 `Hong Kong, China`、`Taipei, China`。来源代码为 IN 的点按同一底图的中国范围核对。美国和英国分别用 `USA`、`UK`，新加坡显示为 `Singapore`。显示名称不改变原有国家或地区统计。
- 每个圆心固定在 GeoNames 城市坐标，半径按固定的对数曲线缓慢增长，其他城市的访问量不影响它。点击密集点可放大查看，放大后可拖动地图，点击复位按钮返回全图。GA4 城市缺失或匹配失败时，仅将该地区纳入国家或地区数。相同国家或地区的同名城市可能合并，位置仅供参考。
- 仓库公开城市汇总、归档截止日期和地图，分支提交之间的差异可能反映各城市每日增量。代码不请求用户标识、访客 IP 或单次访问时间。GA4 自身的采集设置由站主管理。
- 归档不按年清空。每次补齐历史缺口，并重新查询最近四个自然日以计入延迟上报。之后发生的更早数据修订不会自动反映。首次查询从 2026 年 12 月开始，实际数据从 GA4 开始采集时起算。请勿在有数据后随意更换 `start_date`、`property_id` 或 `hostname`。
- 建议定期备份 [cities.json](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/cities.json) 和 [地图](https://raw.githubusercontent.com/Weiran-Xiong/weiran-xiong.github.io/visitor-map/world.svg)。如误修改，用历史提交恢复分支中的这两个文件。若仓库长期无活动，[GitHub 可能暂停定时任务](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)，可在 Actions 重新启用并手动补跑。
- 绘图使用 [analytics2map](https://github.com/michaelsaxon/analytics2map)，底图采用 [Natural Earth](https://www.naturalearthdata.com/) 的 1:1000 万陆地和[中国视角国家面](https://www.naturalearthdata.com/blog/admin-0-countries-point-of-views/)的公共边界（`admin_0_countries_chn`），同属中国的面之间不画国界，城市坐标来自 [GeoNames](https://www.geonames.org/)（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。

## 交互底图与数据来源

- Flag Counter 和地图共用同一宽度，内容最大宽度为 860 像素。交互地图的窗口比例为 2∶1，采用[米勒圆柱投影](https://proj.org/en/stable/operations/projections/mill.html)。默认视野从北纬 84° 到约南纬 58°，放大后可拖动查看极区。边界、河湖、地形、地名和访客点使用同一投影。原始 SVG 仍按等距圆柱投影导出，供旧版归档和无交互的简版地图使用。两项统计取自地图 SVG 内的前两个指标，旧版三项统计文件也可以直接读取。
- 双击空白处或点加号放大，放大后可拖动和滚轮缩放。点击标记可放大其周边，点复位按钮或按 Esc 返回全图。不同屏幕会按可用空间调整英文标注。实线为国界，虚线为一级行政区边界，省州及城市地名随比例尺逐步显示。底图的普通地名只用于定位，不代表有访客。
- `assets/visitor-map/` 中的静态文件随主页发布。首屏使用 `world.json`、`ocean.webp` 和 `relief.webp`。放大后按需加载 `regions.json` 和当前区域的 `terrain-列-行.webp`。无需第三方地图密钥。访客图每次更新只需原有的 GitHub Actions 任务，静态地理资料无需每日生成。无法加载交互层时保留简版 SVG。
- 国家名及国界采用 [Natural Earth China POV](https://www.naturalearthdata.com/blog/admin-0-countries-point-of-views/)。一级行政区及主要城市取自 [Natural Earth 1∶1000 万文化地理数据](https://www.naturalearthdata.com/downloads/10m-cultural-vectors/)，一级行政区根据中国视角字段和中国轮廓过滤。河湖取自 [Natural Earth 自然地理数据](https://www.naturalearthdata.com/downloads/10m-physical-vectors/)。各层在简化后保留经纬度，供区域概览。
- 地形由 [GMT Earth Relief](https://www.generic-mapping-tools.org/remote-datasets/earth-relief.html) 的 2 角分高程网格计算阴影和水深，原始数据为 SRTM15+ V2.7（[Tozer 等，2019](https://doi.org/10.1029/2019EA000658)）。陆地配色参考 [Kottek 等，2006](https://doi.org/10.1127/0941-2948/2006/0130) 的 [Köppen-Geiger 气候分区网格](https://koeppen-geiger.vu-wien.ac.at/present.htm)，用于表示大尺度地理差异。此图仅供浏览，具体地名和边界以当地正式资料为准。
