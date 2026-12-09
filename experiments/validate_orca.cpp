// Build against unmodified OrcaSlicer v2.5.3 interpolation sources.
#include "AdaptivePAInterpolator.hpp"
#include <fstream>
#include <sstream>
#include <iostream>
#include <cmath>
int main(int argc,char **argv) {
    if(argc!=2) return 2;
    std::ifstream input(argv[1]); std::stringstream text; text<<input.rdbuf();
    AdaptivePAInterpolator model;
    if(model.parseAndSetData(text.str()) || !model.isInitialised()) return 3;
    std::string line; std::stringstream rows(text.str()); int count=0;
    while(std::getline(rows,line)) {
        std::stringstream row(line); double pa,q,a; char c1,c2;
        if(!(row>>pa>>c1>>q>>c2>>a) || c1!=',' || c2!=',') return 4;
        double predicted=model(q,a);
        if(!std::isfinite(predicted) || std::abs(predicted-pa)>.00101) return 5;
        count++;
    }
    std::cout<<"OrcaSlicer 2.5.3 accepted "<<count<<" exported rows; grid predictions match.\n";
    return count ? 0:6;
}
