
from functools import cached_property
from pathlib import Path

import h5py
import numpy as np
import yaml
from chemrixs.detector import Detector
from chemrixs.utils import *
import scipy.stats as st


class Integrating():

    
    """
    Class that is called by the small data class to load data from the integrating detectors.

    This class loads data through the Detector class as cached property -
    That way the data is only loaded once it is actually called. This makes it much faster to perform
    small tasks where simple metadata is required, rather than reading in the whole
    header.

    In this class the detectors to be loaded and the respective keys are being defind.

    Anything that is read in is stored in memory so the second access is much faster.
    However, the memory can be released simply by deleting the attribute (it can be
    accessed again, and the data will be re-read).


    Parameters:
    -----------
    intgrp: h5py.Group
        group containing the integrating data defined in the smalldata class

    Attributes
    ----------
    __getattr__:

    summing_channels:
        reducing fim and apd from multichannel waveforms to integrated value for each shot

    countmask: 
        returns integrated data where frames with faulty number of counts have been filtered out



    Notes:
    ------
    TODO: detectors and keys should be moved to yaml file, then loaded here
    Detector and key names may need to be updated if small data structure changes

    """

    def __init__(self, intgrp: h5py.Group, fyaml: dict, epics: dict, scantype: str = '', run: int = 1):
        self.scantype = scantype
        self.yaml = fyaml
        self.epics = epics
        self.run = run

        print(run)
        
        for detector, det_spec_dict in self.yaml['int_detectors'].items():
            if detector in intgrp.keys():
                #Creating a different class for each detector to avoid printing of attributes on all of them
                detobj = type(det_spec_dict["clsname"], (Detector,), {})
                #Create an attribute for each detector which will in turn will have attributes for the keys specified in the dictionary
                setattr(
                    self,
                    detector,
                    detobj(
                        intgrp[detector],
                        self.yaml[det_spec_dict['attrdict']],
                        useDask=det_spec_dict['useDask'],
                        chunks=det_spec_dict['chunks']
                    )
                )
        # # print(sum(self.andor_vls.count_mask))
        # ##### ZY_edits - add timestamp
        self.top_timestamp = (np.asarray(intgrp['timestamp'])
                              if self.yaml.get('timestamp_sort', False) and 'timestamp' in intgrp
                              else None)

        self.get_scanvar(intgrp)
        self.countmask()
        self.summing_channels()

    def __getattr__(self, name):
        #This will create an error if detector is not in the small data file
        if name in self.yaml['int_detectors']:
            raise KeyError(f'{name} is not in this file')       
        return super().__getattribute__(name)
    
    def summing_channels(self):

        #FIXME: case for prereduced fims and APDs
        '''
        Calling function to integrate the waveform for all waveform detectors
        
        These detectors include APDs and fims.
        '''

        for detector in self.yaml['int_detectors']: 
            det = getattr(self,detector)
            print(det)
            sum_channels(det, self.yaml)
            
            #'clearing cache'
            for channel in self.yaml['channels_to_integrate']:
                try:
                    delattr(getattr(self, detector),channel)
                except:
                    'did not delete non existing channel'
            #combine fim1 and fim0 to I0
            if (hasattr(det,'fim_0') and hasattr(det,'fim_1')):
                I0 = det.fim0.copy()+det.fim1.copy()
                setattr(det,'I0',I0)
                delattr(det,'fim0')
                delattr(det,'fim1')
            elif hasattr(det,'fim0'):
                I0 = det.fim0.copy()
                setattr(det,'I0',I0)
                delattr(det,'fim0')
            elif hasattr(det,'fim1'):
                I0 = det.fim0.copy()
                setattr(det,'I0',I0)
                delattr(det,'fim1')


   
    def countmask(self):
        '''
        Function to filter on the counts per integrated frame

        every integratind fram should include the same number of shots
        for some frames this will not be the case due to various issues,
        these frames should be filtered out for all detectors
        '''
            
        for detector, det_spec_dict in self.yaml['int_detectors'].items(): 
            useDask=det_spec_dict['useDask']
            det=getattr(self,detector)

            #####ZY_edits - 062126 - add timestamp sorting and rolling as options before countmask, to fix potential issues with timestamp misalignment and Andor roll (if not already corrected in raw data)
            # ----- SORT + ROLL on the FULL sequence, BEFORE the countmask -----
            if self.yaml.get('timestamp_sort', False) and not useDask:
                idx = np.argsort(self.top_timestamp)          # full timestamp, NOT [countmask]
                for at in self.yaml[det_spec_dict['attrdict']]:
                    setattr(det, at, getattr(det, at)[idx])
                if (self.scantype == 'delay' or self.scantype == 'delay_fly'):
                    setattr(det, 'delay', getattr(det, 'delay')[idx])
                if (self.scantype == 'mono'  or self.scantype == 'mono_fly'):
                    setattr(det, 'mono',  getattr(det, 'mono')[idx])

                if self.yaml.get('andor_roll', False):
                    print('hey yes doing the rolling')
                    setattr(det, 'full_area', np.roll(getattr(det, 'full_area'), 1, axis=0))
                    for at in self.yaml[det_spec_dict['attrdict']]:
                        setattr(det, at, getattr(det, at)[1:])
                    if (self.scantype == 'delay' or self.scantype == 'delay_fly'):
                        setattr(det, 'delay', getattr(det, 'delay')[1:])
                    if (self.scantype == 'mono'  or self.scantype == 'mono_fly'):
                        setattr(det, 'mono',  getattr(det, 'mono')[1:])
#########end changes

            if len(self.yaml['expected_count']) == 0:
                try:
                    expected_count = st.mode(det.count, keepdims=False)[0]
                except:
                    expected_count = st.mode(det.count, keepdims=False)[0]
            else:
                expected_count = self.yaml['expected_count']
            countmask = (det.count<=expected_count+1)&(det.count>=expected_count-1)
            # breakpoint()
            for at in self.yaml[det_spec_dict['attrdict']]:
                # try:
                a = getattr(det,at)
                # except:
                #     raise KeyError(f'{at} not saved under detector {det}')
                if useDask:
                    mask_nd = countmask.reshape((countmask.shape[0],) + (1,) * (a.ndim - 1))
                    masked = a * mask_nd
                else:
                    masked = a[countmask]
                setattr(det, at, masked)
        
            if (self.scantype=='delay' or self.scantype=='delay_fly'):
                a = getattr(det,'delay')
                if useDask:
                    mask_nd = countmask.reshape((countmask.shape[0],) + (1,) * (a.ndim - 1))
                    masked = a * mask_nd
                else:
                    masked = a[countmask]
                setattr(det, 'delay', masked)

            if (self.scantype=='mono' or self.scantype=='mono_fly'):
                a = getattr(det,'mono')
                if useDask:
                    mask_nd = countmask.reshape((countmask.shape[0],) + (1,) * (a.ndim - 1))
                    masked = a * mask_nd
                else:
                    masked = a[countmask]
                setattr(det, 'mono', masked)

    def get_scanvar(self,intgrp):
        if (self.scantype=='mono' or self.scantype=='mono_fly'):
            #FIXME: fix mono scantype
            if len(self.yaml['mono_calib'])==0:
                #FIXME: just place incoming values here
                print('mono is not calibrated')
                for detector in self.yaml['int_detectors']:
                    det = getattr(self,detector)
                    expected_count = st.mode(det.count, keepdims=False)[0] 
                    hrencoder = getattr(det,'mono_encoder')/expected_count #getattr(det,'count') #
                    setattr(det, 'mono', hrencoder)
            else:
                for detector in self.yaml['int_detectors']: 
                    det = getattr(self,detector)
                    mono_calib=[]
                    for i in np.arange(len(self.yaml['mono_calib'])):
                        mono_config = np.asarray(self.yaml['mono_calib'][i])
                        if np.logical_and((self.run>mono_config[0]),(self.run<mono_config[1])):
                            mono_calib = mono_config[2:4]
                    if len(mono_calib)==0:
                        print('mono is not calibrated for this run')
                        for detector in self.yaml['int_detectors']: 
                            det = getattr(self,detector)
                            expected_count = st.mode(det.count, keepdims=False)[0] 
                            hrencoder = getattr(det,'mono_encoder')/expected_count #getattr(det,'count') #
                            setattr(det, 'mono', hrencoder)
                    else:
                        #for integrating detectors, the mono encoder value is the sum over all shots
                        if self.scantype=='mono_fly':
                            expected_count = st.mode(det.count, keepdims=False)[0] 
                            hrencoder = getattr(det,'mono_encoder')/expected_count #getattr(det,'count')
                            tmp = np.polyval(mono_calib,hrencoder)
                            premirror = get_premirror_pitch(self.epics['MONO_premirror_pitch'])
                            mono = mono_energy(tmp,premirror)
                            # mono = np.polyval(self.yaml['mono_calib'],mono)
                            setattr(det, 'mono', mono)
                        elif self.scantype=='mono':
                            #FIXME: how do I here pull the scanvar 
                            expected_count = st.mode(det.count, keepdims=False)[0] 
                            hrencoder = getattr(det,'mono_encoder')/expected_count #getattr(det,'count') #
                            tmp = np.polyval(mono_calib,hrencoder)
                            premirror = get_premirror_pitch(self.epics['MONO_premirror_pitch'])
                            mono = mono_energy(tmp,premirror)
                            # mono = np.polyval(self.yaml['mono_calib'],mono)
                            setattr(det, 'mono', mono)
                            # mono = np.polyval(self.yaml['mono_calib'],hrencoder)
                            # setattr(det, 'mono', mono)
                    
        elif (self.scantype=='delay' or self.scantype==('delay_fly')):
            if self.scantype=='delay':
                delay_attr = self.yaml['scanvar']['delay']
            elif self.scantype=='delay_fly':
                delay_attr = self.yaml['scanvar']['delay']
            #np.logical_or(scan_var_name =='lxt',scan_var_name == 'lxt_ttc')
            for detector in self.yaml['int_detectors']: 
                det = getattr(self,detector)

                expected_count = st.mode(det.count, keepdims=False)[0] 
                count = getattr(det,'count')
                # countmask = getattr(det, 'countmask')
                tmp = intgrp[detector][delay_attr][()]
                delay = tmp.squeeze()/count.squeeze()
                print(f'delay shape {delay.shape}')
                setattr(det, 'delay', delay)
        else:
            print('scanvariable is unkown, binning not possible')



            
